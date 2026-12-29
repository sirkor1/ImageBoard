"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button, Message } from "../../components/ui/controls";
import { PostTime } from "../../components/ui/reading";
import { usePostPages } from "../posts/use-post-pages";
import { useSession } from "../use-session";
import { useHeaderAccount } from "../header-account";
import { decideReport, parseReports, reasons, reportUrl, type Decision, type DecisionResult, type Report } from "./reports";

const errors = {
  invalid: "Проверь данные жалобы в обновлённой очереди.",
  unavailable: "Жалоба недоступна. Обнови очередь.",
  conflict: "По жалобе уже принято другое решение. Обнови очередь.",
  failed: "Не удалось подтвердить решение. Обнови очередь, чтобы проверить результат.",
};

function focusButton(button: HTMLButtonElement | null) {
  button?.focus();
}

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
  const { page, state, section, loadingHeight, linkProps, atEnd, endRef, restart, loadMore, targetMissing } =
    usePostPages(reportUrl, parseReports, userId);
  const active = useRef<AbortController | null>(null);
  const [pending, setPending] = useState<{ id: string; action: Decision } | null>(null);
  const [failure, setFailure] = useState<Exclude<DecisionResult, "applied"> | null>(null);
  const [notice, setNotice] = useState("");
  const sessionChanged = state === "sessionChanged" || failure === "sessionChanged";
  useHeaderAccount(!sessionChanged);

  useEffect(() => () => active.current?.abort(), []);

  async function decide(item: Report, action: Decision) {
    if (active.current || state === "appending" || (item.pendingAction && action !== item.pendingAction)) return;
    const request = new AbortController();
    active.current = request;
    setPending({ id: item.id, action });
    setNotice("");
    const result = await decideReport(item.id, action, userId, request.signal);
    if (request.signal.aborted) return;
    active.current = null;
    setPending(null);
    if (result !== "applied") return setFailure(result);
    setNotice(action === "dismiss" ? "Жалоба отклонена." : item.targetType === "post" ? "Пост скрыт." : "Комментарий скрыт.");
    restart();
  }

  if (state === "missing" || failure === "missing") {
    return <Message kind="error">Очередь доступна только модераторам.</Message>;
  }
  if (sessionChanged) return (
    <>
      <Message kind="error">Сессия завершена или аккаунт изменился.</Message>
      <Button variant="secondary" ref={focusButton} onClick={refresh}>Проверить сессию</Button>
    </>
  );
  if (failure || state === "invalidCursor") return (
    <>
      <Message kind="error">{failure ? errors[failure] : "Продолжение очереди недоступно. Обнови очередь."}</Message>
      <Button variant="secondary" ref={focusButton} onClick={() => { setFailure(null); restart(); }}>
        Обновить очередь
      </Button>
    </>
  );

  return (
    <section ref={section} tabIndex={-1} aria-label="Жалобы на рассмотрении"
      style={state === "loading" ? { minHeight: loadingHeight } : undefined}>
      {notice && <Message>{notice}</Message>}
      {targetMissing && state !== "loading" && state !== "failed" && (
        <Message>
          Не удалось вернуться к прежней жалобе.
          {page.items.length > 0 && " Выбери жалобу в обновлённой очереди."}
        </Message>
      )}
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
                  <strong>{reasons[item.reason]}</strong> · {item.pendingAction ? "Скрытие не завершено" : "На рассмотрении"}
                  <div className="report-meta hint">
                    <span>№ {item.id}</span>
                    <PostTime value={item.createdAt} />
                  </div>
                  <div className="report-actions">
                    <Link className="open-post" href={url} {...linkProps(item.id)}>
                      {comment ? "Открыть комментарий" : "Открыть пост"}
                    </Link>
                    <DecisionButtons item={item} decide={decide} disabled={!!pending || state === "appending"}
                      pending={pending?.id === item.id ? pending.action : undefined} />
                  </div>
                </li>
              );
            })}
          </ol>
          {state === "appendFailed" && <Message kind="error">Не удалось загрузить следующие жалобы.</Message>}
          {page.next && (
            <Button variant="secondary" disabled={!!pending} pending={state === "appending"} onClick={loadMore}>
              {state === "appending" ? "Загружаем…" : state === "appendFailed" ? "Попробовать ещё раз" : "Показать ещё"}
            </Button>
          )}
          {atEnd && <p className="hint" role="status" tabIndex={-1} ref={endRef}>Конец очереди</p>}
        </>
      )}
    </section>
  );
}

function DecisionButtons({ item, decide, disabled, pending }: {
  item: Report;
  decide: (item: Report, action: Decision) => void;
  disabled: boolean;
  pending?: Decision;
}) {
  const [confirming, setConfirming] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const post = item.targetType === "post";
  const hide = post ? "Скрыть пост" : "Скрыть комментарий";

  useEffect(() => {
    if (!confirming) return;
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, [confirming]);

  function close() {
    dialog.current?.close();
    setConfirming(false);
  }

  return (
    <div className="report-actions" role="group" aria-label={`Решение по жалобе № ${item.id}`}>
      {!item.pendingAction && (
        <Button variant="secondary" disabled={disabled} pending={pending === "dismiss"} onClick={() => decide(item, "dismiss")}>
          {pending === "dismiss" ? "Отклоняем…" : "Отклонить жалобу"}
        </Button>
      )}
      <Button variant="secondary" disabled={disabled} pending={pending === "hide"} aria-haspopup="dialog"
        onClick={() => setConfirming(true)}>
        {pending === "hide" ? "Скрываем…" : item.pendingAction ? "Завершить скрытие" : hide}
      </Button>
      {confirming && (
        <dialog className="report-dialog" aria-labelledby="hide-title" aria-describedby="hide-effect" ref={dialog} onCancel={close}>
          <h2 id="hide-title">{hide}?</h2>
          <p className="hint">№ {item.id}</p>
          <p id="hide-effect">{post
            ? "Пост исчезнет из лент и станет недоступен по ссылке."
            : "Текст комментария будет удалён без возможности восстановления. Все ответы останутся в обсуждении."}</p>
          <div className="report-actions">
            <Button variant="secondary" onClick={close}>Отмена</Button>
            <Button onClick={() => { close(); decide(item, "hide"); }}>{hide}</Button>
          </div>
        </dialog>
      )}
    </div>
  );
}
