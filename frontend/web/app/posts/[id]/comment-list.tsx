import { Vote } from "../../voting/votes";
import { ReportButton } from "../../moderation/report-form";
import { useVirtualizer } from "@tanstack/react-virtual";
import { memo, useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Message } from "../../../components/ui/controls";
import { AuthorLink, authorLabel } from "../../author-link";
import type { Comment, Level, Levels } from "./comment-data";
import type { CommentTarget } from "./use-comment-pages";

const dates = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
const virtualThreshold = 100;

type Actions = {
  userId?: string;
  guest: boolean;
  choose: (id: string) => void;
  remove: (item: Comment) => void;
  load: (parent: Comment | null, level?: Level, trigger?: HTMLButtonElement) => void;
};
type ListProps = Actions & {
  levels: Levels;
  byId: Map<string, Comment>;
  target?: CommentTarget;
  onHandled: () => void;
};

type RowProps = Actions & {
  item: Comment;
  parent?: Comment;
  level?: Level;
  expanded: boolean;
  toggle: (id: string) => void;
};

const CommentRow = memo(function CommentRow({
  item, parent, userId, guest, choose, remove, level, expanded, toggle, load,
}: RowProps) {
  return (
    <>
      <div className="field-footer">
        <AuthorLink {...item.author} />
        <time className="hint" dateTime={item.createdAt}>{dates.format(new Date(item.createdAt))}</time>
      </div>
      {parent && <a className="parent-link" href={`#comment-${parent.id}`}>
        В ответ на комментарий · {authorLabel(parent.author.displayName)}
      </a>}
      <p className={item.status === "Active" ? "reading-text" : "hint"} dir="auto">{item.text}</p>
      <div className="comment-actions">
        {item.status === "Active" && <Vote kind="comment" id={item.id} />}
        {(userId || guest) && item.canReply && (
          <Button id={`reply-${item.id}`} variant="text" aria-haspopup={guest ? "dialog" : undefined}
            onClick={() => choose(item.id)}>Ответить</Button>
        )}
        {(item.hasReplies || level) && (
          <Button variant="text" aria-expanded={expanded} onClick={event => {
            if (!expanded && !level) load(item, undefined, event.currentTarget);
            toggle(item.id);
          }}>
            {expanded ? "Свернуть ответы" : "Показать ответы"}
          </Button>
        )}
        {item.status === "Active" && userId === item.author.userId && (
          <Button variant="text" onClick={() => remove(item)}>Удалить</Button>
        )}
        {item.status === "Active" && userId && <ReportButton targetType="comment" targetId={item.id} />}
      </div>
      {!item.canReply && <Message kind="empty">Достигнут предел вложенности ответов.</Message>}
    </>
  );
});

type Pager = { id: string; parent: Comment | null; level: Level; depth: number };
type Row = Comment | Pager;

// Продолжение уровня идёт сразу после его последней видимой ветки.
function visibleRows(levels: Levels, expanded: Set<string>) {
  const rows: Row[] = [];
  const stack: Row[] = [];
  function push(parent: Comment | null) {
    const level = levels.get(parent?.id ?? null);
    if (!level) return;
    if (level.nextCursor !== null || level.state) {
      stack.push({ id: "more-" + parent?.id, level, parent, depth: parent ? parent.depth + 1 : 0 });
    }
    for (let i = level.items.length - 1; i >= 0; i--) stack.push(level.items[i]);
  }
  push(null);
  while (stack.length) {
    const row = stack.pop()!;
    rows.push(row);
    if (!("level" in row) && expanded.has(row.id)) push(row);
  }
  return rows;
}

export const CommentList = memo(function CommentList({
  levels, byId, userId, guest, choose, remove, load, target, onHandled,
}: ListProps) {
  const viewport = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(() => new Set<string>());
  const toggle = useCallback((id: string) => {
    setExpanded(current => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);
  const virtualized = byId.size > virtualThreshold;
  const rows = useMemo(() => visibleRows(levels, expanded), [levels, expanded]);
  const key = useCallback((index: number) => rows[index].id, [rows]);
  const virtual = useVirtualizer<HTMLDivElement, HTMLLIElement>({
    enabled: virtualized,
    count: rows.length,
    getScrollElement: () => viewport.current,
    getItemKey: key,
    estimateSize: () => 168,
    overscan: 5,
  });
  const windowRows = virtual.getVirtualItems();
  const previousWindow = useRef(windowRows);

  useLayoutEffect(() => {
    const before = previousWindow.current;
    previousWindow.current = windowRows;
    const active = document.activeElement;
    if (!active || !viewport.current?.contains(active)) return;

    // После изменения кегля виртуализатор уточняет высоты. Обычная прокрутка
    // не меняет размер строки в фокусе и не должна возвращать к ней читателя.
    const index = active.closest("li")?.dataset.index;
    if (index === undefined) return;
    const row = windowRows.find(item => item.index === Number(index));
    const old = row && before.find(item => item.key === row.key);
    if (old && row && old.size !== row.size) active.scrollIntoView({ block: "nearest" });
  }, [windowRows]);

  useLayoutEffect(() => {
    if (!target || !byId.has(target.id)) return;
    const { id, action } = target;
    const index = action === "focus" ? rows.findIndex(item => item.id === id) : -1;
    if (index >= 0) {
      let cancelled = false;
      function focus() {
        if (cancelled) return;
        const element = document.getElementById(`comment-${id}`);
        element?.focus({ preventScroll: true });
        element?.scrollIntoView({ block: "nearest" });
        onHandled();
      }
      // На узком экране высоты соседних строк уточняются после первого кадра.
      if (virtualized) virtual.scrollToIndex(index, { align: "start", onSettled: focus });
      else focus();
      return () => { cancelled = true; };
    }
    // Ссылка или только что отправленный ответ могут вести в свёрнутую ветку.
    const next = new Set(expanded);
    let parent = action === "expand" ? id : byId.get(id)?.parentId;
    while (parent) {
      next.add(parent);
      parent = byId.get(parent)?.parentId;
    }
    if (next.size !== expanded.size) setExpanded(next);
    if (action === "expand" || next.size === expanded.size) onHandled();
  }, [byId, expanded, target, virtualized, onHandled, rows, virtual]);

  function content(row: Row) {
    if ("level" in row) {
      const { level, parent } = row;
      const loading = level.state === "loading";
      const failed = level.state === "failed";
      return (
        <>
          {failed && <Message kind="error">Не удалось загрузить {parent ? "ответы" : "комментарии"}.</Message>}
          <Button variant="secondary" aria-disabled={loading} aria-busy={loading}
            onClick={event => load(parent, level, event.currentTarget)}>
            {loading ? (parent ? "Загружаем ответы…" : "Загружаем комментарии…")
              : failed ? "Повторить загрузку" : parent ? "Показать ещё ответы" : "Показать ещё комментарии"}
          </Button>
        </>
      );
    }
    return <CommentRow item={row} parent={row.parentId ? byId.get(row.parentId) : undefined}
      userId={userId} guest={guest} choose={choose} remove={remove} load={load} level={levels.get(row.id)}
      expanded={expanded.has(row.id)} toggle={toggle} />;
  }

  function renderRow(row: Row, index: number, start?: number) {
    const pager = "level" in row;
    return (
      <li key={row.id} className={row.depth ? "reply" : undefined} role={pager ? "presentation" : undefined}
        id={pager ? undefined : `comment-${row.id}`} tabIndex={pager ? undefined : -1}
        aria-setsize={virtualized && !pager ? rows.length : undefined}
        aria-posinset={virtualized && !pager ? index + 1 : undefined}
        data-index={virtualized ? index : undefined} ref={virtualized ? virtual.measureElement : undefined}
        style={{
          paddingInlineStart: row.depth ? `calc(${Math.min(row.depth, 5)} * var(--gutter))` : undefined,
          transform: start !== undefined ? `translateY(${start}px)` : undefined,
        }}>
        {content(row)}
      </li>
    );
  }

  if (!byId.size) return <Message kind="empty">Пока нет комментариев.</Message>;
  if (!virtualized) return <ol>{rows.map((row, index) => renderRow(row, index))}</ol>;
  return (
    <div className="thread-viewport" ref={viewport} tabIndex={0} role="group" aria-label="Ветки комментариев">
      <ol style={{ height: virtual.getTotalSize() }}>
        {windowRows.map(({ index, start }) => renderRow(rows[index], index, start))}
      </ol>
    </div>
  );
});
