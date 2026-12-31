"use client";

import type { ReactNode } from "react";
import { MorphingModal } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/ui";

export function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel = "确认",
  cancelLabel = "取消",
  danger = false,
  loading = false,
  children,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  description?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  loading?: boolean;
  children?: ReactNode;
}) {
  return (
    <MorphingModal
      viewId={open ? "confirm" : null}
      onClose={loading ? () => undefined : onClose}
      placement="center"
      ariaLabel={title}
      labels={{ close: "关闭" }}
      className="max-w-md"
    >
      <h2 className="text-lg font-semibold text-foreground">{title}</h2>
      {description ? (
        <div className="mt-2 text-sm leading-6 text-muted-foreground">{description}</div>
      ) : null}
      {children ? <div className="mt-4">{children}</div> : null}
      <div className="mt-6 flex flex-wrap justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={onClose} disabled={loading}>
          {cancelLabel}
        </Button>
        <Button
          size="sm"
          onClick={onConfirm}
          disabled={loading}
          className={cn(
            danger &&
              "bg-destructive text-destructive-foreground hover:bg-destructive/90 focus-visible:outline-destructive",
          )}
        >
          {loading ? "处理中…" : confirmLabel}
        </Button>
      </div>
    </MorphingModal>
  );
}
