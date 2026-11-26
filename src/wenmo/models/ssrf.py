"""`base_url` 校验：SSRF 防护（D22 / V-22 ~ V-24）。

策略（保存时校验 + 连接前再校验，双保险）：

| 地址类别 | `protocol=openai`（远程厂商） | `protocol=local`（自建/局域网） |
|---|---|---|
| 公网 IP / 域名 | 允许 | 允许 |
| 环回 `127.0.0.0/8`、`::1` | **拒绝** | 允许 |
| 私网 `10/8`、`172.16/12`、`192.168/16`、`fc00::/7` | **拒绝** | 允许 |
| 链路本地 `169.254/16`、`fe80::/10`（含云元数据 169.254.169.254） | **拒绝** | **拒绝** |
| 未指定 / 组播 / 保留段（`0.0.0.0`、`240/4` …） | **拒绝** | **拒绝** |
| 云元数据专用主机名（`metadata.google.internal` 等） | **拒绝** | **拒绝** |
| 本机/内网主机名（`localhost`、`*.local`、`*.internal` …） | **拒绝** | 允许（本意就是局域网端点） |

注意 `::1` 在 Python 的 `ipaddress` 里带 `is_reserved=True`，
"保留段一律拒绝"因此必须**排除环回**，否则 `http://[::1]:11434` 会被误杀。

保存阶段**不解析域名**（离线环境下也要能填 `https://api.deepseek.com`），
只拦 IP 字面量与已知本机主机名；连接前用 `resolve=True` 再解析一次，
防止"公网域名指向 127.0.0.1"这类 DNS rebinding 绕过。
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

from wenmo.core.enums import Protocol
from wenmo.core.errors import base_url_blocked, base_url_invalid, base_url_unresolved

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = frozenset({"metadata.google.internal", "metadata", "instance-data"})
LOCAL_HOSTNAMES = frozenset({"localhost"})
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".localdomain", ".intranet")


def validate_base_url(raw_url: str, *, protocol: Protocol, resolve: bool = False) -> str:
    """校验并规范化 `base_url`；不合法时抛 422 `BASE_URL_INVALID` / `BASE_URL_BLOCKED`。

    返回去掉尾部 `/` 的 URL（便于后续拼 `/models`）。
    """
    value = (raw_url or "").strip()
    if not value:
        raise base_url_invalid("不能为空", base_url=value)

    parts = urlsplit(value)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise base_url_invalid("只支持 http / https", base_url=value)
    if not parts.netloc:
        raise base_url_invalid("缺少主机名", base_url=value)
    if parts.username or parts.password:
        raise base_url_invalid("不能把账号密码写进 URL（请用 API Key 字段）", base_url=value)
    if parts.query or parts.fragment:
        raise base_url_invalid("不能带查询串或锚点", base_url=value)

    host = (parts.hostname or "").lower()
    if not host:
        raise base_url_invalid("缺少主机名", base_url=value)
    try:
        port = parts.port
    except ValueError as exc:
        raise base_url_invalid("端口非法", base_url=value) from exc

    _check_host(host, protocol=protocol, base_url=value)
    if resolve:
        _resolve_and_check(host, port=port or _default_port(parts.scheme), protocol=protocol, base_url=value)

    netloc = host if port is None else f"{host}:{port}"
    if ":" in host:  # IPv6 字面量要保留方括号
        netloc = f"[{host}]" if port is None else f"[{host}]:{port}"
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), netloc, path, "", ""))


def _default_port(scheme: str) -> int:
    return 443 if scheme.lower() == "https" else 80


def _check_host(host: str, *, protocol: Protocol, base_url: str) -> None:
    if host in BLOCKED_HOSTNAMES:
        raise base_url_blocked(f"{host} 是云元数据/内部服务主机名", base_url=base_url)

    is_local_name = host in LOCAL_HOSTNAMES or host.endswith(LOCAL_SUFFIXES)
    if is_local_name:
        if protocol is Protocol.local:
            return
        raise base_url_blocked("本机主机名只允许 protocol=local（本地模型）", base_url=base_url)

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # 普通域名：保存阶段放行，连接前再解析校验
        return
    _check_address(address, protocol=protocol, base_url=base_url)


def _check_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address, *, protocol: Protocol, base_url: str
) -> None:
    if address.is_link_local:
        raise base_url_blocked("链路本地地址（含云元数据 169.254.169.254）不允许作为模型端点", base_url=base_url)
    if address.is_unspecified or address.is_multicast:
        raise base_url_blocked("未指定 / 组播地址不允许作为模型端点", base_url=base_url)
    # 保留段拒绝，但环回要放行给 protocol=local（`::1` 在 ipaddress 里被标成 reserved）
    if address.is_reserved and not address.is_loopback:
        raise base_url_blocked("保留段地址不允许作为模型端点", base_url=base_url)
    if protocol is Protocol.openai and not address.is_global:
        raise base_url_blocked("私网/环回地址只允许 protocol=local；远程厂商请填公网地址", base_url=base_url)


def _resolve_and_check(host: str, *, port: int, protocol: Protocol, base_url: str) -> None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise base_url_unresolved(host) from exc
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        _check_address(address, protocol=protocol, base_url=base_url)


__all__ = ["validate_base_url"]
