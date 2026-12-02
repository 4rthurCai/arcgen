import * as Select from "@radix-ui/react-select";
import { useEffect, useRef, useState, type AriaAttributes } from "react";
import "./choice.css";

type Choice = string | { value: string; label: string; disabled?: boolean };
type Props = Pick<AriaAttributes, "aria-label" | "aria-labelledby" | "aria-describedby"> & {
  options: readonly Choice[];
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  id?: string;
  name?: string;
  form?: string;
  required?: boolean;
  native?: boolean;
  disabled?: boolean;
  placeholder?: string;
  className?: string;
};

/** A select-only popup. required is semantic; validate in the app, or opt into native constraints. */
export function ChoiceField({ options, value, defaultValue, onValueChange, name, form,
  required, native, disabled, placeholder, ...field }: Props) {
  const choices = options.map(option => typeof option === "string" ? { value: option, label: option } : option);
  const hasEmptyOption = choices.some(option => option.value === "");
  const [localValue, setLocalValue] = useState(defaultValue ?? (hasEmptyOption ? "" : undefined));
  const raw = value ?? localValue;
  const initial = useRef(raw);
  const [control, setControl] = useState<HTMLButtonElement | HTMLSelectElement | null>(null);
  const resetting = useRef(false);
  useEffect(() => {
    const owner = control?.form;
    if (!owner) return;
    // Both renderings follow the original business value across option loads and
    // renderer changes. The form's reset event can also be cancelled.
    const reset = (event: Event) => {
      resetting.current = true;
      // A browser may run microtasks between native event listeners. Wait for
      // bubbling (including React's onReset) and the default action to finish.
      setTimeout(() => {
        resetting.current = false;
        if (event.defaultPrevented) return;
        if (control instanceof HTMLSelectElement) control.value = value ?? initial.current ?? "";
        if (value === undefined) setLocalValue(initial.current);
        if (raw !== initial.current) onValueChange?.(initial.current ?? "");
      }, 0);
    };
    owner.addEventListener("reset", reset, true);
    return () => owner.removeEventListener("reset", reset, true);
  }, [control, form, raw, value, onValueChange]);
  const change = (next: string | undefined) => {
    if (resetting.current) return;
    if (value === undefined) setLocalValue(next);
    onValueChange?.(next ?? "");
  };
  if (native) {
    return <select {...field} ref={setControl} name={name} form={form} required={required} disabled={disabled}
      value={raw ?? ""} onChange={event => change(event.currentTarget.value)}>
      {!hasEmptyOption && <option value="" disabled>{placeholder}</option>}
      {choices.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
    </select>;
  }
  // Radix reserves the empty string for its placeholder. Encode every option
  // equally so an actual empty value is selectable and no value can collide.
  const selected = choices.find(option => option.value === raw);
  return <Select.Root value={raw === undefined ? "" : ":" + raw} form={form} disabled={disabled}
    // The hidden native mirror can emit "" while asynchronously loaded options
    // catch up with this value. No item has that key: a real empty option is ":".
    // Parent updates and our form-reset handler already own clearing the value.
    onValueChange={key => { if (key) change(key.slice(1)); }}>
    {name && <input type="hidden" name={name} form={form} value={selected?.value ?? ""}
      disabled={disabled || selected?.disabled || (raw !== undefined && !selected)} />}
    <Select.Trigger {...field} form={form} ref={setControl} aria-required={required || undefined} data-choice-field="">
      <Select.Value placeholder={placeholder}>{selected?.label ?? placeholder}</Select.Value><Select.Icon />
    </Select.Trigger>
    <Select.Content position="popper" sideOffset={2} collisionPadding={4} data-choice-popup="">
      <Select.Viewport>
        {choices.map(option => <Select.Item key={option.value} value={":" + option.value} disabled={option.disabled}>
          <Select.ItemText>{option.label}</Select.ItemText>
        </Select.Item>)}
      </Select.Viewport>
    </Select.Content>
  </Select.Root>;
}
