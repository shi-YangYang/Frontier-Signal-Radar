"use client";

import {
  forwardRef,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";
import { Input } from "@/components/motion/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/motion/select";
import { cn } from "@/lib/ui";

export { Input };
export type { InputProps, InputClassNames } from "@/components/motion/input";

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  TextareaHTMLAttributes<HTMLTextAreaElement>
>(function Textarea({ className, rows = 4, ...props }, ref) {
  return (
    <textarea
      ref={ref}
      rows={rows}
      className={cn("native-field min-h-[88px] leading-6", className)}
      {...props}
    />
  );
});

export function FormField({
  label,
  htmlFor,
  hint,
  error,
  required,
  children,
  className,
}: {
  label?: ReactNode;
  htmlFor?: string;
  hint?: ReactNode;
  error?: string;
  required?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      {label ? (
        <label
          htmlFor={htmlFor}
          className="flex items-center gap-1 text-sm font-medium leading-5 text-foreground"
        >
          {label}
          {required ? (
            <span className="text-destructive" aria-hidden="true">
              *
            </span>
          ) : null}
        </label>
      ) : null}
      {children}
      {error ? (
        <p role="alert" className="px-1 text-xs leading-4 text-destructive">
          {error}
        </p>
      ) : hint ? (
        <p className="text-xs leading-5 text-muted-foreground">{hint}</p>
      ) : null}
    </div>
  );
}

export type SelectOption = {
  value: string;
  label: string;
  disabled?: boolean;
};

/**
 * beui Select with an optional label. A wrapping label names the trigger button
 * without changing the upstream component API.
 */
export function FieldSelect({
  value,
  onValueChange,
  options,
  placeholder = "请选择",
  label,
  hint,
  error,
  className,
  disabled,
  ariaLabel,
}: {
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  label?: string;
  hint?: ReactNode;
  error?: string;
  className?: string;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  const control = (
    <Select
      value={value}
      onValueChange={onValueChange}
      disabled={disabled}
      className={cn("w-full", className)}
    >
      <SelectTrigger className="rounded-2xl bg-card">
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );

  if (!label) {
    return (
      <div className="flex min-w-0 flex-col gap-1.5">
        <span className="sr-only">{ariaLabel ?? placeholder}</span>
        {control}
        {error ? <p className="px-1 text-xs leading-4 text-destructive">{error}</p> : null}
      </div>
    );
  }

  return (
    <label className="flex min-w-0 flex-col gap-1.5">
      <span className="px-1 text-sm font-medium leading-5 text-foreground">{label}</span>
      {control}
      {error ? (
        <span role="alert" className="px-1 text-xs leading-4 text-destructive">
          {error}
        </span>
      ) : hint ? (
        <span className="px-1 text-xs leading-5 text-muted-foreground">{hint}</span>
      ) : null}
    </label>
  );
}

export function CheckboxField({
  checked,
  onCheckedChange,
  label,
  description,
  disabled,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5 rounded-lg py-1.5 text-sm">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onCheckedChange(event.target.checked)}
        className="mt-1 size-4 shrink-0 accent-[var(--primary)]"
      />
      <span className="min-w-0">
        <span className="block font-medium text-foreground">{label}</span>
        {description ? (
          <span className="mt-0.5 block text-xs leading-5 text-muted-foreground">{description}</span>
        ) : null}
      </span>
    </label>
  );
}
