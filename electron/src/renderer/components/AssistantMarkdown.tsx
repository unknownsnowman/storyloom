import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { openWebSource } from '../api/client.ts';

export function AssistantMarkdown({ text }: { text: string }) {
  return <div className="assistant-markdown">
    <Markdown
      remarkPlugins={[remarkGfm]}
      skipHtml
      disallowedElements={['img']}
      urlTransform={(url) => /^https?:\/\//i.test(url) ? url : ''}
      components={{
        a({ href, children }) {
          return href ? <a href={href} onClick={(event) => {
            event.preventDefault();
            void openWebSource(href);
          }}>{children}</a> : <span>{children}</span>;
        },
        table({ children }) {
          return <div className="assistant-markdown-table"><table>{children}</table></div>;
        },
      }}>{text}</Markdown>
  </div>;
}
