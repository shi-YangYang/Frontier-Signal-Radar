"use client";

import { ThemeToggle as BeuiThemeToggle } from "@/components/motion/theme-toggle";
import { cn } from "@/lib/ui";

export function ThemeToggle({ className }: { className?: string }) {
  return (
    <BeuiThemeToggle
      variant="rectangle"
      start="bottom-up"
      labels={{ switchToLight: "切换到浅色模式", switchToDark: "切换到深色模式" }}
      className={cn(
        "inline-flex size-9 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
        className,
      )}
      iconClassName="size-[18px]"
    />
  );
}
