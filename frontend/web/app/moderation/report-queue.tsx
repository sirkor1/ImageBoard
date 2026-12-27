"use client";

import Link from "next/link";
import { Button, Message } from "../../components/ui/controls";
import { PostTime } from "../../components/ui/reading";
import { usePostPages } from "../posts/use-post-pages";
import { useSession } from "../use-session";
import { parseReports, reasons, reportUrl } from "./reports";

export function ReportQueue() {
  const { session, refresh } = useSession();
  if (session === "loading") return <Message>Проверяем сессию…</Message>;
  if (session === "failed") return (
    <>
      <Message kind="error">Не удалось проверить сессию.</Message>
      <Button variant="secondary" onClick={refresh}>Проверить сессию</Button>
    </>
  );
  if (!session) return <p>Для просмотра жалоб нужно войти. <Link href="/login">Войти</Link></p>;
  return <Queue key={session.userId} userId={session.userId} refresh={refresh} />;
}

function Queue({ userId, refresh }: { userId: string; refresh: () => void }) {
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore } =
    usePostPages(reportUrl, parseReports, userId);

  if (state === "missing") return <Message kind="error">Очередь доступна только модераторам площадки.</Message>;
  if (state === "sessionChanged") return (
    <>
      <Message kind="error">Сессия завершена или аккаунт изменился.</Message>
      <Button variant="secondary" onClick={refresh}>Проверить сессию</Button>
    </>
  );

  return (
    <section ref={section} tabIndex={-1} aria-label="Жалобы на рассмотрении"
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      {state === "loading" ? <Message>Загружаем жалобы…</Message> : state === "failed" ? (
        <>
          <Message kind="error">Не удалось загрузить жалобы.</Message>
          <Button variant="secondary" onClick={restart}>Попробовать ещё раз</Button>
        </>
      ) : !page.items.length ? <Message kind="empty">Пока нет жалоб.</Message> : (
        <>
          <ol className="entries">
            {page.items.map(item => {
              const comment = item.targetType === "comment";
              const url = `/posts/${item.postId}` + (comment ? `#comment-${item.targetId}` : "");
              return (
                <li key={item.id}>
                  <strong>{reasons[item.reason]}</strong> · На рассмотрении
                  <div className="report-meta hint">
                    <span>№ {item.id}</span>
                    <PostTime value={item.createdAt} />
                  </div>
                  <Link className="open-post" href={url} {...linkProps(item.id)}>
                    {comment ? "Открыть комментарий" : "Открыть пост"}
                  </Link>
                </li>
              );
            })}
          </ol>
          {state === "appendFailed" && <Message kind="error">Не удалось загрузить следующие жалобы.</Message>}
          {state === "invalidCursor" && (
            <>
              <Message kind="error">Продолжение очереди недоступно.</Message>
              <Button variant="secondary" onClick={restart}>Обновить очередь</Button>
            </>
          )}
          {page.next && (
            <Button variant="secondary" pending={state === "appending"} onClick={loadMore}>
              {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
            </Button>
          )}
          {atEnd && <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец очереди</p>}
        </>
      )}
    </section>
  );
}
