import { useCallback, useEffect, useRef } from "react";
import { readingSignals } from "./reading-signals";

export function useOpenedPost(userId: string | undefined, postId: string) {
  const openedId = useRef<string | null>(null);
  useEffect(() => {
    if (!userId || openedId.current === postId) return;
    const signals = readingSignals(userId);
    function opened() {
      if (openedId.current === postId || document.visibilityState !== "visible") return;
      openedId.current = postId;
      document.removeEventListener("visibilitychange", opened);
      signals.record(postId, "viewed");
      signals.flush();
    }
    document.addEventListener("visibilitychange", opened);
    // Отложенный запуск позволяет отменить пробное монтирование React до отправки.
    const start = window.setTimeout(opened, 0);
    return () => {
      window.clearTimeout(start);
      document.removeEventListener("visibilitychange", opened);
    };
  }, [postId, userId]);
}

type Card = { element: HTMLElement; id: string; timer?: number; viewed: boolean; scroll: number };

export function useCardHistory(userId: string | undefined) {
  const nodes = useRef(new Set<HTMLElement>());
  const active = useRef<{ observer: IntersectionObserver; visible: Map<Element, Card> } | null>(null);
  const register = useCallback((element: HTMLElement | null) => {
    if (!element) return;
    nodes.current.add(element);
    active.current?.observer.observe(element);
    return () => {
      nodes.current.delete(element);
      const current = active.current;
      if (!current) return;
      current.observer.unobserve(element);
      window.clearTimeout(current.visible.get(element)?.timer);
      current.visible.delete(element);
    };
  }, []);

  useEffect(() => {
    if (!userId) return;
    const signals = readingSignals(userId);
    const visible = new Map<Element, Card>();

    function update(card: Card) {
      const { top, bottom, height } = card.element.getBoundingClientRect();
      const shown = Math.min(innerHeight, bottom) - Math.max(0, top);
      const foreground = document.visibilityState === "visible";
      if (!foreground || shown <= 0 || !card.element.isConnected) {
        window.clearTimeout(card.timer);
        visible.delete(card.element);
        if (foreground && !card.viewed && card.element.isConnected && height > 0 &&
          ((bottom <= 0 && scrollY > card.scroll) || (top >= innerHeight && scrollY < card.scroll)))
          signals.record(card.id, "seen");
        return;
      }
      if (shown < Math.min(height, innerHeight) / 2) {
        window.clearTimeout(card.timer);
        card.timer = undefined;
      } else if (!card.viewed && card.timer === undefined) {
        card.timer = window.setTimeout(() => {
          // Перепроверяем геометрию, если таймер опередил доставку события наблюдателя.
          update(card);
          if (!visible.has(card.element) || card.timer === undefined) return;
          card.viewed = true;
          signals.record(card.id, "viewed");
        }, 1000);
      }
    }

    function measure() {
      visible.forEach(update);
    }

    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const element = entry.target as HTMLElement;
        const id = element.dataset.readingId;
        if (!id || document.visibilityState !== "visible") continue;
        if (entry.isIntersecting && !visible.has(element))
          visible.set(element, { element, id, viewed: false, scroll: scrollY });
        const card = visible.get(element);
        if (card) update(card);
      }
    }, { threshold: [0, 0.001, 0.5] });
    active.current = { observer, visible };
    nodes.current.forEach(element => observer.observe(element));

    function visibility() {
      measure();
      if (document.visibilityState !== "visible") signals.flush();
      else {
        observer.disconnect();
        nodes.current.forEach(element => observer.observe(element));
      }
    }

    window.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    window.addEventListener("pagehide", signals.flush);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      active.current = null;
      observer.disconnect();
      visible.forEach(card => window.clearTimeout(card.timer));
      window.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
      window.removeEventListener("pagehide", signals.flush);
      document.removeEventListener("visibilitychange", visibility);
      signals.flush();
    };
  }, [userId]);
  return register;
}
