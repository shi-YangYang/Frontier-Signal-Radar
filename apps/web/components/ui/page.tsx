"use client";

import { useState, type ReactNode } from "react";
import { PanelRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/beui";
import { cn } from "@/lib/ui";

export function PageStack({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("page-stack", className)}>{children}</div>;
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  meta,
  className,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  meta?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("flex flex-col gap-3", className)}>
      <div className={cn("flex flex-col gap-3 sm:flex-row sm:justify-between", description ? "sm:items-start" : "sm:items-center")}>
        <div className="min-w-0 space-y-1">
          {eyebrow ? <div className="eyebrow">{eyebrow}</div> : null}
          <h1 className="page-title">{title}</h1>
          {description ? (
            <div className="max-w-3xl text-sm leading-6 text-muted-foreground">{description}</div>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </div>
      {meta ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] leading-5 text-muted-foreground">
          {meta}
        </div>
      ) : null}
    </header>
  );
}

export function SectionHeading({
  title,
  meta,
  action,
  id,
  className,
}: {
  title: ReactNode;
  meta?: ReactNode;
  action?: ReactNode;
  id?: string;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-2", className)}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <h2 id={id} className="scroll-mt-24 text-base font-semibold leading-6 text-foreground">
          {title}
        </h2>
        {meta ? <span className="text-[13px] leading-5 text-muted-foreground">{meta}</span> : null}
      </div>
      {action ? <div className="flex flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}

export function Toolbar({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-card p-2.5",
        className,
      )}
    >
      {children}
    </div>
  );
}

/** Two-column desktop layout with a 312px aside; on smaller screens the aside opens in a beui Drawer. */
export function PageWithAside({
  children,
  aside,
  asideTitle = "辅助信息",
  className,
}: {
  children: ReactNode;
  aside: ReactNode;
  asideTitle?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <div className="mb-3 flex justify-end xl:hidden">
        <Button variant="secondary" size="sm" onClick={() => setOpen(true)}>
          <PanelRight className="size-3.5" aria-hidden="true" />
          {asideTitle}
        </Button>
      </div>
      <div className={cn("grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_312px]", className)}>
        <div className="page-stack min-w-0">{children}</div>
        <aside className="hidden min-w-0 xl:block" aria-label={asideTitle}>
          <div className="page-stack sticky top-[84px]">{aside}</div>
        </aside>
      </div>
      <Drawer
        open={open}
        onOpenChange={setOpen}
        side="right"
        ariaLabel={asideTitle}
        labels={{ close: "关闭" }}
        className="w-[min(360px,90vw)] overflow-y-auto p-5"
      >
        <div className="page-stack">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{asideTitle}</h2>
            <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
              关闭
            </Button>
          </div>
          {aside}
        </div>
      </Drawer>
    </>
  );
}

export function MetaDot() {
  return <span aria-hidden="true" className="inline-block size-1 rounded-full bg-border-strong" />;
}
