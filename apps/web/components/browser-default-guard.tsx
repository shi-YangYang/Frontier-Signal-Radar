"use client";

import { useEffect } from "react";

const NATIVE_BEHAVIOR_SELECTOR =
  'input, textarea, select, option, [contenteditable="true"], [data-browser-native="true"]';

function keepsNativeBehavior(target: EventTarget | null): boolean {
  return target instanceof Element && Boolean(target.closest(NATIVE_BEHAVIOR_SELECTOR));
}

/**
 * Removes browser chrome-like defaults so the product behaves like an app:
 * right-click menus, text selection, dragging, drop-navigation, pinch/wheel zoom
 * and overscroll are disabled while inputs keep their native editing behavior.
 */
export function BrowserDefaultGuard() {
  useEffect(() => {
    const onContextMenu = (event: MouseEvent) => {
      if (!keepsNativeBehavior(event.target)) event.preventDefault();
    };
    const onSelectStart = (event: Event) => {
      if (!keepsNativeBehavior(event.target)) event.preventDefault();
    };
    const onDragStart = (event: DragEvent) => event.preventDefault();
    const onDrop = (event: DragEvent) => {
      if (!keepsNativeBehavior(event.target)) event.preventDefault();
    };
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) event.preventDefault();
    };
    const onTouchMove = (event: TouchEvent) => {
      if (event.touches.length > 1) event.preventDefault();
    };
    const onGesture = (event: Event) => event.preventDefault();
    const onKeyDown = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      const key = event.key.toLowerCase();
      if (["s", "p", "u", "+", "-", "=", "0"].includes(key)) event.preventDefault();
    };

    document.addEventListener("contextmenu", onContextMenu);
    document.addEventListener("selectstart", onSelectStart);
    document.addEventListener("dragstart", onDragStart);
    document.addEventListener("dragover", onDrop);
    document.addEventListener("drop", onDrop);
    document.addEventListener("touchmove", onTouchMove, { passive: false });
    document.addEventListener("gesturestart", onGesture);
    window.addEventListener("wheel", onWheel, { passive: false });
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("contextmenu", onContextMenu);
      document.removeEventListener("selectstart", onSelectStart);
      document.removeEventListener("dragstart", onDragStart);
      document.removeEventListener("dragover", onDrop);
      document.removeEventListener("drop", onDrop);
      document.removeEventListener("touchmove", onTouchMove);
      document.removeEventListener("gesturestart", onGesture);
      window.removeEventListener("wheel", onWheel);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  return null;
}
