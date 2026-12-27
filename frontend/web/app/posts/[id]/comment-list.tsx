import { useVirtualizer } from "@tanstack/react-virtual";
import { memo, useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Message } from "../../../components/ui/controls";
import { AuthorLink, authorLabel } from "../../author-link";
import type { Comment } from "./comment-data";

const dates = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
const virtualThreshold = 100;

type Actions = { signedIn: boolean; choose: (id: string) => void };
type ListProps = Actions & {
  items: Comment[];
  byId: Map<string, Comment>;
  focusId?: string;
  onFocused: () => void;
};

type RowProps = Actions & {
  item: Comment;
  parent?: Comment;
  replies: number;
  expanded: boolean;
  toggle: (id: string) => void;
};

const CommentRow = memo(function CommentRow({ item, parent, signedIn, choose, replies, expanded, toggle }: RowProps) {
  return (
    <>
      <div className="field-footer">
        <AuthorLink {...item.author} />
        <time className="hint" dateTime={item.createdAt}>{dates.format(new Date(item.createdAt))}</time>
      </div>
      {parent && <a className="parent-link" href={`#comment-${parent.id}`}>
        В ответ на комментарий · {authorLabel(parent.author.displayName)}
      </a>}
      <p className="reading-text" dir="auto">{item.text}</p>
      <div className="comment-actions">
        {signedIn && <Button variant="text" onClick={() => choose(item.id)}>Ответить</Button>}
        {replies > 0 && (
          <Button variant="text" aria-expanded={expanded} onClick={() => toggle(item.id)}>
            {expanded ? "Свернуть ответы" : `Показать ответы (${replies})`}
          </Button>
        )}
      </div>
    </>
  );
});

function groupByParent(items: Comment[]) {
  const groups = new Map<string | null, Comment[]>();
  for (const item of items) {
    const group = groups.get(item.parentId);
    if (group) group.push(item);
    else groups.set(item.parentId, [item]);
  }
  return groups;
}

// Обходим дерево без рекурсии. Внутри каждого уровня сохраняем порядок API.
function visibleRows(groups: Map<string | null, Comment[]>, expanded: Set<string>) {
  const rows: Comment[] = [];
  const stack = [...(groups.get(null) ?? [])].reverse();
  while (stack.length) {
    const item = stack.pop()!;
    rows.push(item);
    const children = groups.get(item.id);
    if (children && expanded.has(item.id)) {
      for (let i = children.length - 1; i >= 0; i--) stack.push(children[i]);
    }
  }
  return rows;
}

export const CommentList = memo(function CommentList({ items, byId, signedIn, choose, focusId, onFocused }: ListProps) {
  const viewport = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(() => new Set<string>());
  const toggle = useCallback((id: string) => {
    setExpanded(current => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);
  const groups = useMemo(() => items.length > virtualThreshold ? groupByParent(items) : null, [items]);
  const rows = useMemo(() => groups ? visibleRows(groups, expanded) : items, [groups, expanded, items]);
  const key = useCallback((index: number) => rows[index].id, [rows]);
  const virtual = useVirtualizer<HTMLDivElement, HTMLLIElement>({
    enabled: !!groups,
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
    if (!focusId) return;
    if (!byId.has(focusId)) return onFocused();
    const index = rows.findIndex(item => item.id === focusId);
    if (index >= 0) {
      let cancelled = false;
      function focus() {
        if (cancelled) return;
        const element = document.getElementById(`comment-${focusId}`);
        element?.focus({ preventScroll: true });
        element?.scrollIntoView({ block: "nearest" });
        onFocused();
      }
      // На узком экране высоты соседних строк уточняются после первого кадра.
      if (groups) virtual.scrollToIndex(index, { align: "start", onSettled: focus });
      else focus();
      return () => { cancelled = true; };
    }
    // Ссылка или только что отправленный ответ могут вести в свёрнутую ветку.
    const next = new Set(expanded);
    let parent = byId.get(focusId)?.parentId;
    while (parent) {
      next.add(parent);
      parent = byId.get(parent)?.parentId;
    }
    if (next.size === expanded.size) onFocused();
    else setExpanded(next);
  }, [byId, expanded, focusId, groups, onFocused, rows, virtual]);

  function content(item: Comment) {
    return <CommentRow item={item} parent={item.parentId ? byId.get(item.parentId) : undefined}
      signedIn={signedIn} choose={choose} replies={groups?.get(item.id)?.length ?? 0}
      expanded={expanded.has(item.id)} toggle={toggle} />;
  }

  if (!items.length) return <Message kind="empty">Пока нет комментариев.</Message>;
  if (!groups) return (
    <ol>
      {items.map(item => (
        <li key={item.id} className={item.parentId ? "reply" : undefined}
          id={`comment-${item.id}`} tabIndex={-1}>{content(item)}</li>
      ))}
    </ol>
  );
  return (
    <div className="thread-viewport" ref={viewport} tabIndex={0} role="group" aria-label="Ветки комментариев">
      <ol style={{ height: virtual.getTotalSize() }}>
        {windowRows.map(({ index, start }) => (
          <li key={rows[index].id} className={rows[index].parentId ? "reply" : undefined}
            id={`comment-${rows[index].id}`} tabIndex={-1}
            aria-setsize={rows.length} aria-posinset={index + 1}
            data-index={index} ref={virtual.measureElement} style={{ transform: `translateY(${start}px)` }}>
            {content(rows[index])}
          </li>
        ))}
      </ol>
    </div>
  );
});
