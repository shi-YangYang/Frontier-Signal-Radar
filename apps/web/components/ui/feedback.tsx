"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import {
  AlertTriangle,
  Inbox,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldAlert,
  type LucideIcon,
} from "lucide-react";
import { Alert, AlertIcon, AlertTitle, AnimatedBadge, Card } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { isApiError, toApiError, type ApiError } from "@/lib/api";
import {
  kindStatusMeta,
  verificationMeta,
  type BadgeMeta,
  type Tone,
} from "@/lib/labels";
import { buttonClass, cn } from "@/lib/ui";

export function StatusBadge({
  kind = "task",
  value,
  label,
  tone,
  size = "sm",
  showIcon = true,
  className,
}: {
  kind?: string;
  value?: unknown;
  label?: string;
  tone?: Tone;
  size?: "sm" | "md";
  showIcon?: boolean;
  className?: string;
}) {
  let meta: BadgeMeta;
  if (label && tone) meta = { label, tone };
  else if (kind === "verification") meta = verificationMeta(value);
  else {
    const computed = kindStatusMeta(kind, value);
    meta = { label: label ?? computed.label, tone: tone ?? computed.tone };
  }
  return (
    <AnimatedBadge
      status={meta.tone}
      size={size}
      showIcon={showIcon}
      pulse={meta.tone === "loading"}
      className={cn("max-w-full", className)}
    >
      {meta.label}
    </AnimatedBadge>
  );
}

export function VerificationBadge({
  value,
  size = "sm",
}: {
  value: unknown;
  size?: "sm" | "md";
}) {
  return <StatusBadge kind="verification" value={value} size={size} />;
}

type AlertTone = "info" | "success" | "warning" | "danger" | "neutral";

const ALERT_VARIANT: Record<AlertTone, "default" | "info" | "success" | "warning" | "destructive"> = {
  info: "info",
  success: "success",
  warning: "warning",
  danger: "destructive",
  neutral: "default",
};

const ALERT_TONE_CLASS: Record<AlertTone, string> = {
  info: "border-[color-mix(in_oklab,var(--primary)_25%,var(--border))]",
  success:
    "border-[color-mix(in_oklab,var(--success)_28%,var(--border))] bg-[color-mix(in_oklab,var(--success)_8%,var(--card))] text-[var(--success)]",
  warning:
    "border-[color-mix(in_oklab,var(--warning)_30%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_9%,var(--card))] text-[var(--warning)]",
  danger: "bg-[color-mix(in_oklab,var(--destructive)_7%,var(--card))]",
  neutral: "bg-card",
};

export function InlineAlert({
  variant = "info",
  tone,
  title,
  children,
  action,
  className,
}: {
  variant?: AlertTone;
  tone?: AlertTone;
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  const resolved = tone ?? variant;
  return (
    <Alert
      variant={ALERT_VARIANT[resolved]}
      className={cn("p-3.5", ALERT_TONE_CLASS[resolved], className)}
    >
      <AlertIcon />
      <div className="min-w-0 flex-1">
        {title ? (
          <AlertTitle className="text-sm font-semibold leading-5">{title}</AlertTitle>
        ) : null}
        {children ? (
          <div className="mt-1 text-sm leading-6 text-foreground/80 [&_a]:underline">
            {children}
          </div>
        ) : null}
        {action ? <div className="mt-2.5 flex flex-wrap items-center gap-2">{action}</div> : null}
      </div>
    </Alert>
  );
}

export function LoadingBlock({ lines = 3, className }: { lines?: number; className?: string }) {
  return (
    <div role="status" aria-label="正在加载" className={cn("space-y-2.5", className)}>
      {Array.from({ length: lines }).map((_, index) => (
        <div
          key={index}
          className="skeleton-line"
          style={{ width: `${92 - ((index * 17) % 36)}%` }}
        />
      ))}
      <span className="sr-only">正在加载…</span>
    </div>
  );
}

export function LoadingState({
  label = "正在加载…",
  rows = 3,
  className,
}: {
  label?: string;
  rows?: number;
  className?: string;
}) {
  return (
    <Card size="compact" className={cn("gap-4", className)} aria-busy="true">
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
        {label}
      </div>
      <LoadingBlock lines={rows} />
    </Card>
  );
}

export function errorHeadline(error: unknown): { title: string; description: string } {
  const apiError = toApiError(error);
  if (apiError.status === 403 || apiError.status === 404) {
    return { title: "内容不可用或无权访问", description: "请确认链接是否正确，或联系管理员确认访问权限。" };
  }
  if (apiError.status === 401) {
    return { title: "登录已失效", description: "请重新登录后继续。" };
  }
  if (apiError.status === 0 || apiError.code === "network_error") {
    return { title: "网络连接失败", description: apiError.message || "请检查网络后重试。" };
  }
  return {
    title: "暂时无法加载",
    description: apiError.message || "请稍后重试。",
  };
}

export function ErrorState({
  error,
  title,
  onRetry,
  compact = false,
  className,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
  compact?: boolean;
  className?: string;
}) {
  const info = errorHeadline(error);
  const apiError: ApiError = toApiError(error);
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-col gap-3 rounded-2xl border border-[color-mix(in_oklab,var(--destructive)_30%,var(--border))] bg-[color-mix(in_oklab,var(--destructive)_6%,var(--card))] p-4 text-sm sm:flex-row sm:items-start",

        className,
      )}
    >
      <div className="grid size-8 shrink-0 place-items-center rounded-full bg-destructive/10 text-destructive">
        <AlertTriangle className="size-4" aria-hidden="true" />
      </div>
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-foreground">{title ?? info.title}</p>
        <p className="mt-0.5 leading-6 text-muted-foreground">{info.description}</p>
        {apiError.traceId && !compact ? (
          <p className="mt-1 font-mono text-[11px] text-muted-foreground/80">
            追踪编号：{apiError.traceId}
          </p>
        ) : null}
        {onRetry ? (
          <div className="mt-3">
            <Button variant="secondary" size="sm" onClick={onRetry}>
              <RefreshCw className="size-3.5" aria-hidden="true" />
              重试
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function EmptyState({
  icon: Icon = Inbox,
  title,
  description,
  action,
  className,
}: {
  icon?: LucideIcon;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-2.5 rounded-2xl border border-dashed border-border bg-card/60 px-6 py-10 text-center",
        className,
      )}
    >
      <div className="grid size-10 place-items-center rounded-full bg-muted text-muted-foreground">
        <Icon className="size-5" aria-hidden="true" />
      </div>
      <p className="text-base font-semibold text-foreground">{title}</p>
      {description ? (
        <div className="max-w-md text-sm leading-6 text-muted-foreground">{description}</div>
      ) : null}
      {action ? <div className="mt-2 flex flex-wrap justify-center gap-2">{action}</div> : null}
    </div>
  );
}

export function AccessDenied({
  title = "内容不可用或无权访问",
  description = "当前账号没有查看此页面的权限。如需访问，请联系管理员或团队负责人。",
  backHref = "/today",
}: {
  title?: string;
  description?: string;
  backHref?: string;
}) {
  return (
    <div className="mx-auto flex min-h-[55vh] w-full max-w-xl flex-col items-center justify-center px-4 text-center">
      <div className="grid size-14 place-items-center rounded-2xl border border-border bg-card text-muted-foreground shadow-sm">
        <ShieldAlert className="size-6" aria-hidden="true" />
      </div>
      <p className="eyebrow mt-5 justify-center">
        <LockKeyhole className="size-3.5" aria-hidden="true" />
        受限页面
      </p>
      <h1 className="mt-2 text-xl font-semibold text-foreground">{title}</h1>
      <p className="mt-2 max-w-md text-sm leading-6 text-muted-foreground">{description}</p>
      <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
        <Link href={backHref} className={buttonClass("primary", "md")}>
          返回今日
        </Link>
      </div>
    </div>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  return <InlineAlert variant="danger">{isApiError(error) ? error.message : toApiError(error).message}</InlineAlert>;
}
