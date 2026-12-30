import { cn } from "@/lib/utils";

export type UiButtonVariant =
  | "primary"
  | "secondary"
  | "ghost"
  | "outline"
  | "destructive"
  | "link";

export type UiButtonSize = "xs" | "sm" | "md" | "lg" | "icon" | "icon-sm";

const VARIANT_CLASS: Record<UiButtonVariant, string> = {
  primary: "bg-primary text-primary-foreground hover:bg-primary/90",
  secondary:
    "border border-border bg-card text-foreground hover:border-border-strong hover:bg-muted/50",
  ghost: "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
  outline:
    "border border-border bg-transparent text-foreground hover:border-border-strong hover:bg-muted/50",
  destructive: "bg-destructive text-destructive-foreground hover:bg-destructive/90",
  link: "h-auto rounded-md px-0 text-link hover:underline",
};

const SIZE_CLASS: Record<UiButtonSize, string> = {
  xs: "h-7 gap-1 px-2.5 text-xs",
  sm: "h-8 gap-1.5 px-3 text-xs",
  md: "h-10 gap-2 px-5 text-sm",
  lg: "h-12 gap-2 px-6 text-base",
  icon: "size-9 p-0",
  "icon-sm": "size-8 p-0",
};

/** Shared button styles for links and beui buttons. */
export function buttonClass(
  variant: UiButtonVariant = "primary",
  size: UiButtonSize = "md",
  extra?: string,
) {
  return cn(
    "inline-flex shrink-0 items-center justify-center rounded-full font-medium whitespace-nowrap select-none transition-colors",
    "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
    "disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50",
    VARIANT_CLASS[variant],
    variant !== "link" && SIZE_CLASS[size],
    extra,
  );
}

export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName.toLowerCase();
  if (["input", "textarea", "select", "option"].includes(tag)) return true;
  return Boolean(target.closest("[contenteditable='true']"));
}

export { cn };
