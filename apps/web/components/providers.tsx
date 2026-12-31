"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { usePathname } from "next/navigation";
import { ThemeProvider } from "next-themes";
import { Toaster } from "@/components/motion/animated-toast-stack";
import { BrowserDefaultGuard } from "@/components/browser-default-guard";
import { get, isAbortError, post, toApiError, type ApiError } from "@/lib/api";
import {
  canAccessAdmin,
  hasRole,
  normalizeMe,
  toText,
  type MeData,
  type ScopeOption,
  type SessionUser,
} from "@/lib/normalize";

type SessionContextValue = {
  me: MeData | null;
  user: SessionUser | null;
  scopes: ScopeOption[];
  preferences: Record<string, unknown>;
  collections: Record<string, unknown>[];
  views: Record<string, unknown>[];
  watches: Record<string, unknown>[];
  history: Record<string, unknown>[];
  loading: boolean;
  error: ApiError | null;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
  scopeId: string;
  setScopeId: (id: string) => void;
  isAdmin: boolean;
  canAdmin: boolean;
  hasRole: (role: string) => boolean;
};

const SessionContext = createContext<SessionContextValue | null>(null);

function readStoredScope(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.localStorage.getItem("fsr-scope") ?? "";
  } catch {
    return "";
  }
}

function storeScope(id: string) {
  if (typeof window === "undefined") return;
  try {
    if (id) window.localStorage.setItem("fsr-scope", id);
    else window.localStorage.removeItem("fsr-scope");
  } catch {
    // Storage can be unavailable in private mode; scope still works in memory.
  }
}

function pickScope(scopes: ScopeOption[], current: string): string {
  if (current && scopes.some((scope) => scope.id === current)) return current;
  const stored = readStoredScope();
  if (stored && scopes.some((scope) => scope.id === stored)) return stored;
  return scopes[0]?.id ?? "";
}

function SessionProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const isLoginRoute = pathname === "/login";
  const [me, setMe] = useState<MeData | null>(null);
  const [loading, setLoading] = useState(!isLoginRoute);
  const [error, setError] = useState<ApiError | null>(null);
  const [scopeId, setScopeIdState] = useState("");
  const loadedRef = useRef(false);
  const scopeRef = useRef("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await get<unknown>("/me");
      const normalized = normalizeMe(response.data);
      setMe(normalized);
      const nextScope = pickScope(normalized.scopes, scopeRef.current);
      scopeRef.current = nextScope;
      setScopeIdState(nextScope);
      storeScope(nextScope);
    } catch (err) {
      if (isAbortError(err)) return;
      setError(toApiError(err));
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (pathname === "/login") {
      loadedRef.current = false;
      setLoading(false);
      return;
    }
    if (loadedRef.current) return;
    loadedRef.current = true;
    void load();
  }, [pathname, load]);

  const refresh = useCallback(async () => {
    loadedRef.current = true;
    await load();
  }, [load]);

  const setScopeId = useCallback((id: string) => {
    scopeRef.current = id;
    setScopeIdState(id);
    storeScope(id);
  }, []);

  const logout = useCallback(async () => {
    try {
      await post("/auth/logout", {}, { skipAuthRedirect: true });
    } catch {
      // The local session is cleared regardless so the user can sign in again.
    }
    loadedRef.current = false;
    setMe(null);
    setScopeId("");
    if (typeof window !== "undefined") window.location.assign("/login");
  }, [setScopeId]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const density = toText(me?.preferences?.density, "comfortable");
    document.documentElement.dataset.density = density === "compact" ? "compact" : "comfortable";
  }, [me]);

  const value = useMemo<SessionContextValue>(
    () => ({
      me,
      user: me?.user ?? null,
      scopes: me?.scopes ?? [],
      preferences: me?.preferences ?? {},
      collections: me?.collections ?? [],
      views: me?.views ?? [],
      watches: me?.watches ?? [],
      history: me?.history ?? [],
      loading,
      error,
      refresh,
      logout,
      scopeId,
      setScopeId,
      isAdmin: hasRole(me, "admin"),
      canAdmin: canAccessAdmin(me),
      hasRole: (role: string) => hasRole(me, role),
    }),
    [me, loading, error, refresh, logout, scopeId, setScopeId],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useSession must be used inside Providers");
  return context;
}

export function Providers({ children }: { children: ReactNode }) {
  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="light"
      enableSystem
      storageKey="fsr-theme"
    >
      <SessionProvider>
        <BrowserDefaultGuard />
        {children}
        <Toaster
          position="top-right"
          closeButton
          richColors
          maxVisible={4}
          labels={{ dismiss: "关闭提示", region: "通知" }}
        />
      </SessionProvider>
    </ThemeProvider>
  );
}
