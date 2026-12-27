import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";

type Action = { variant?: "primary" | "secondary" | "text" };

export function Button({ type = "button", variant = "primary", pending, disabled, className = "", ...props }:
  ComponentProps<"button"> & Action & { pending?: boolean }) {
  return <button {...props} type={type} className={`action ${variant} ${className}`}
    disabled={disabled || pending} aria-busy={pending || undefined} />;
}

export function ActionLink({ variant = "primary", className = "", ...props }: ComponentProps<typeof Link> & Action) {
  return <Link {...props} className={`action ${variant} ${className}`} />;
}

type FieldProps = {
  id: string;
  label: string;
  hint?: ReactNode;
  error?: string;
} & (
  | ({ as?: "input" } & ComponentProps<"input">)
  | ({ as: "textarea" } & ComponentProps<"textarea">)
  | ({ as: "select" } & ComponentProps<"select">)
);

export function Field({ id, label, hint, error, ...control }: FieldProps) {
  const description = [hint && id + "-hint", error && id + "-error", control["aria-describedby"]]
    .filter(Boolean).join(" ");
  const common = {
    id,
    "aria-invalid": error ? true : control["aria-invalid"],
    "aria-describedby": description || undefined,
  };
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {renderControl(control)}
      {hint && <div className="hint" id={id + "-hint"}>{hint}</div>}
      {error && <p className="error" id={id + "-error"}>{error}</p>}
    </div>
  );

  function renderControl(props: typeof control) {
    if (props.as === "textarea") {
      const { as, ...attributes } = props;
      return <textarea {...attributes} {...common} />;
    }
    if (props.as === "select") {
      const { as, ...attributes } = props;
      return <select {...attributes} {...common} />;
    }
    const { as, ...attributes } = props;
    return <input {...attributes} {...common} />;
  }
}

export function Message({ kind = "status", children }: {
  kind?: "error" | "status" | "empty";
  children: ReactNode;
}) {
  const error = kind === "error";
  return <p role={error ? "alert" : kind === "status" ? "status" : undefined}
    className={error ? "error" : "hint"}>{children}</p>;
}
