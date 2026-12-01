import { useLayoutEffect, useRef } from "react";
import type { DialogHTMLAttributes, SyntheticEvent } from "react";

type ModalProps = Omit<DialogHTMLAttributes<HTMLDialogElement>, "open" | "onClose"> & {
  onClose: (event: SyntheticEvent<HTMLDialogElement>) => void;
};

/** Mount while open. Give the dialog its name and clear the opening state in onClose. */
export function ModalDialog({ onClose, ...props }: ModalProps) {
  const ref = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  return <dialog {...props} ref={ref} data-arc-modal="" onClose={event => {
    // A nested dialog can close, and StrictMode can reopen this dialog before a queued close event.
    if (event.target === event.currentTarget && !event.currentTarget.open) onClose(event);
  }} />;
}
