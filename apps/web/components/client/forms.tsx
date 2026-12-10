"use client";

import { useEffect, useRef, type ComponentProps, type ReactNode } from "react";
import { useFormStatus } from "react-dom";

import type { FormState } from "@/app/(studio)/actions";

import { Icon, type IconId } from "../icons";
import { Banner, Button } from "../ui";
import studio from "../studio.module.css";

export const INITIAL_FORM_STATE: FormState = { error: null, code: null };

/** Disabled while the form is submitting, so a double click can never submit twice. */
export function SubmitButton({
  children,
  pendingLabel,
  icon,
  ...rest
}: {
  children: ReactNode;
  pendingLabel: string;
  icon?: IconId;
} & Omit<ComponentProps<typeof Button>, "type" | "icon">) {
  const { pending } = useFormStatus();
  return (
    <Button
      type="submit"
      disabled={pending || rest.disabled}
      aria-disabled={pending || rest.disabled}
      {...rest}
    >
      {pending ? <Icon name="loader" size={18} className="phimai-spin" /> : icon && <Icon name={icon} size={18} />}
      {pending ? pendingLabel : children}
    </Button>
  );
}

export function FormError({ state }: { state: FormState }) {
  if (!state.error) return null;
  return (
    <Banner tone="error" live="assertive">
      {state.error}
    </Banner>
  );
}

/** Native <dialog>: focus trap, Esc to close and inert background come from the browser. */
export function ConfirmDialog({
  open,
  onClose,
  title,
  children,
  actions,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  actions: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      className={studio.dialog}
      onClose={onClose}
      aria-labelledby="dialog-title"
    >
      <div className={studio.dialogBody}>
        <h2 id="dialog-title" className={studio.dialogTitle}>
          {title}
        </h2>
        {children}
        <div className={studio.dialogActions}>{actions}</div>
      </div>
    </dialog>
  );
}
