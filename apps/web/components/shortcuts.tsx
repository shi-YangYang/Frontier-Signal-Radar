"use client";

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";
import { isEditableTarget } from "@/lib/ui";

const DETAIL_ROUTE = /^\/(events|topics|entities|competitors)\/[^/]+\/?$/;

/**
 * Global shortcuts:
 * - `/` focuses the topbar search
 * - J / K dispatch fsr:navigate (next / previous event on detail pages)
 * - S dispatches fsr:favorite (detail page toggles favorite)
 * - Esc returns from detail routes (dialogs handle Esc themselves)
 * Shortcuts are ignored while focus is in an input, textarea, select or editable region.
 */
export function Shortcuts() {
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.repeat) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (isEditableTarget(event.target)) return;

      if (event.key === "/") {
        const input = document.querySelector<HTMLInputElement>("#global-search");
        if (!input) return;
        event.preventDefault();
        input.focus();
        input.select();
        return;
      }

      if (event.key === "Escape") {
        if (document.querySelector('[role="dialog"]')) return;
        if (DETAIL_ROUTE.test(pathname)) {
          event.preventDefault();
          router.back();
        }
        return;
      }

      const key = event.key.toLowerCase();
      if (key === "j" || key === "k") {
        event.preventDefault();
        window.dispatchEvent(
          new CustomEvent("fsr:navigate", { detail: { direction: key === "j" ? "next" : "prev" } }),
        );
        return;
      }

      if (key === "s") {
        event.preventDefault();
        window.dispatchEvent(new CustomEvent("fsr:favorite"));
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pathname, router]);

  return null;
}
