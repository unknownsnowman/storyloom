"""Connect the existing HTTP and Agent entry points to the analysis process."""

from __future__ import annotations

import uuid
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError
from wenmo.jobs.views import JobOut
from wenmo.models.credentials import resolve_model
from wenmo.models.policy import enforce_local_only
from wenmo.writing import structure
from wenmo.writing.analysis_contract import AnalysisRequest, AnalysisTask, BookAnalysisOut, PublishedAnalysis


class _RemoteError(BaseModel):
    code: str
    message: str
    context: dict[str, object]


class RemoteAnalysisService:
    def __init__(self, session: Session, endpoint: str, token: str) -> None:
        try:
            parsed = urlsplit(endpoint)
            port = parsed.port
        except ValueError as exc:
            raise ApiError(503, "ANALYSIS_SERVICE_CONFIG", "分析服务地址无效") from exc
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or not port
            or parsed.netloc != f"127.0.0.1:{port}"
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or len(token) < 32
            or not token.isascii()
            or any(char.isspace() for char in token)
        ):
            raise ApiError(503, "ANALYSIS_SERVICE_CONFIG", "请核对本机分析服务地址和进程间调用令牌")
        self.session = session
        self.endpoint = endpoint.rstrip("/")
        self.token = token

    def _call[Output: BaseModel](
        self,
        method: str,
        path: str,
        output: type[Output],
        *,
        data: dict[str, object] | None = None,
        params: dict[str, int] | None = None,
    ) -> Output:
        try:
            response = httpx.request(
                method,
                f"{self.endpoint}/v1/projects/{path}",
                headers={"Authorization": f"Bearer {self.token}"},
                json=data,
                params=params,
                timeout=httpx.Timeout(15.0, connect=2.0),
                follow_redirects=False,
                trust_env=False,
            )
        except httpx.RequestError as exc:
            raise ApiError(503, "ANALYSIS_SERVICE_UNAVAILABLE", "无法连接本机分析服务，请检查服务状态") from exc
        try:
            if response.status_code == 401:
                raise ApiError(503, "ANALYSIS_SERVICE_CONFIG", "分析服务调用令牌不匹配")
            if response.is_success:
                return output.model_validate_json(response.content)
            if 400 <= response.status_code < 600:
                error = _RemoteError.model_validate_json(response.content)
                raise ApiError(response.status_code, error.code, error.message, context=error.context)
        except ValidationError as exc:
            raise ApiError(502, "ANALYSIS_SERVICE_RESPONSE", "分析服务返回的数据与接口约定不一致") from exc
        raise ApiError(502, "ANALYSIS_SERVICE_RESPONSE", "分析服务返回了意外的响应")

    def overview(self, project_id: uuid.UUID) -> BookAnalysisOut:
        return self._call("GET", f"{project_id}/analysis", BookAnalysisOut)

    def submit(self, project_id: uuid.UUID, options: AnalysisRequest, *, request_id: uuid.UUID | None = None) -> JobOut:
        # FastAPI still owns model credentials and the Python worker rechecks this policy on execution.
        structure.get_project(self.session, project_id)
        enforce_local_only(self.session, project_id=project_id, model=resolve_model(self.session), tool="analyze_book")
        payload: dict[str, object] = options.model_dump(mode="json", exclude_defaults=True)
        if request_id is not None:
            payload["request_id"] = str(request_id)
        return self._call("POST", f"{project_id}/analysis/tasks", JobOut, data=payload)

    def status(self, project_id: uuid.UUID, job_id: uuid.UUID | None = None) -> AnalysisTask:
        suffix = f"/{job_id}" if job_id else ""
        return self._call("GET", f"{project_id}/analysis/tasks{suffix}", AnalysisTask)

    def results(
        self, project_id: uuid.UUID, job_id: uuid.UUID, *, offset: int = 0, limit: int = 5
    ) -> PublishedAnalysis:
        return self._call(
            "GET",
            f"{project_id}/analysis/tasks/{job_id}/results",
            PublishedAnalysis,
            params={"offset": offset, "limit": limit},
        )

    def retry(self, project_id: uuid.UUID, job_id: uuid.UUID) -> JobOut:
        return self._call("POST", f"{project_id}/analysis/tasks/{job_id}/retry", JobOut)
