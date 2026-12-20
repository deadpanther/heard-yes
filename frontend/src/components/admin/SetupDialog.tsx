import { type ReactNode, useEffect, useRef } from "react";

export function SetupDialog({ titleId, close, children }: { titleId: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return <dialog ref={ref} className="setup-dialog admin-card" aria-labelledby={titleId}
    onCancel={(event) => { event.preventDefault(); close(); }}>{children}</dialog>;
}
