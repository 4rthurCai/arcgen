import * as Select from "@radix-ui/react-select";
import type { AriaAttributes } from "react";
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
  disabled?: boolean;
  placeholder?: string;
  className?: string;
};

/** A select-only field for an in-page option popup. Label it like a native select. */
export function ChoiceField({ options, value, defaultValue, onValueChange, name, form,
  required, disabled, placeholder, ...field }: Props) {
  const choices = options.map(option => typeof option === "string" ? { value: option, label: option } : option);
  const control = { value, defaultValue, name, form, required, disabled };
  // A native field owns browser validation focus. It also preserves real empty
  // option values, which the popup reserves for its placeholder.
  const hasEmptyOption = choices.some(option => option.value === "");
  if (required || hasEmptyOption) {
    return <select {...field} {...control} defaultValue={value === undefined ? defaultValue ?? "" : undefined}
      onChange={event => onValueChange?.(event.currentTarget.value)}>
      {!hasEmptyOption && <option value="" disabled>{placeholder}</option>}
      {choices.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
    </select>;
  }
  return <Select.Root {...control} onValueChange={onValueChange}>
    <Select.Trigger {...field} data-choice-field=""><Select.Value placeholder={placeholder} /><Select.Icon /></Select.Trigger>
    <Select.Content position="popper" sideOffset={2} collisionPadding={4} data-choice-popup="">
      <Select.Viewport>
        {choices.map(option => <Select.Item key={option.value} value={option.value} disabled={option.disabled}>
          <Select.ItemText>{option.label}</Select.ItemText>
        </Select.Item>)}
      </Select.Viewport>
    </Select.Content>
  </Select.Root>;
}
