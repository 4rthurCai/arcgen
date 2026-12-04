import { useState } from 'react';
import { ModalDialog } from './lib/dialog';

export function DialogExample() {
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  return <>
    <button onClick={() => setOpen(true)}>Edit stock filter</button>
    {open && <ModalDialog aria-labelledby="filter-title" onClose={() => setOpen(false)}>
      <h2 id="filter-title">Stock filter</h2>
      <label>Threshold<input defaultValue="2" /></label>
      {/* These native attributes are newer than the pinned React typings. */}
      <button {...{popoverTarget: "hints"}}>Show hints</button>
      <div id="hints" {...{popover: "auto"}}>Available quantities</div>
      <button onClick={() => setConfirm(true)}>Review changes</button>
      {confirm && <ModalDialog aria-label="Confirmation" onClose={() => setConfirm(false)}>
        <form method="dialog"><button>Back to edits</button></form>
      </ModalDialog>}
      <button onClick={() => setOpen(false)}>Discard filter</button>
    </ModalDialog>}
  </>;
}
