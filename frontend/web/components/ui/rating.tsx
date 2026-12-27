import { Button } from "./controls";

type Choice = -1 | 0 | 1;

export function Rating({ label, score, choice, pending, error, onVote, onGuestVote, idPrefix }: {
  label: string;
  idPrefix?: string;
  score: number;
  choice: Choice;
  pending?: boolean;
  error?: string;
  onVote?: (value: Choice) => void;
  onGuestVote?: (triggerId: string) => void;
}) {
  if (!onVote && !onGuestVote) return <span className="rating hint">Рейтинг {score}</span>;

  function action(value: 1 | -1) {
    const selected = choice === value;
    const name = value === 1 ? "За" : "Против";
    return (
      <Button id={idPrefix && `${idPrefix}-${value}`} variant="text" aria-label={name} title={selected ? "Отменить голос" : name}
        aria-pressed={onGuestVote ? undefined : selected} aria-disabled={pending}
        aria-haspopup={onGuestVote ? "dialog" : undefined}
        onClick={event => {
          if (pending) return;
          if (onGuestVote) onGuestVote(event.currentTarget.id);
          else onVote?.(selected ? 0 : value);
        }}>
        <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor"
          strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d={value === 1 ? "M4 10l6-6 6 6M10 4v12" : "M4 10l6 6 6-6M10 16V4"} />
        </svg>
      </Button>
    );
  }

  return (
    <div className="rating-row">
      <div className="rating" role="group" aria-label={label} aria-busy={pending}>
        {action(1)}
        <span aria-live="polite" aria-atomic="true" title="Рейтинг">{onGuestVote && "Рейтинг "}{score}</span>
        {action(-1)}
      </div>
      {error && <span className="error" role="alert">{error}</span>}
    </div>
  );
}
