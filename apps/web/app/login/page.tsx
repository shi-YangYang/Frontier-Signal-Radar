"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Eye, EyeOff, Globe2, LockKeyhole, Mail } from "lucide-react";
import { BrandWordmark } from "@/components/brand-mark";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { InlineAlert } from "@/components/ui/feedback";
import { Input } from "@/components/ui/form";
import { apiErrorMessage, fieldError, post, toApiError } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { isRecord, optionalText, toRecord, toText } from "@/lib/normalize";

type OidcProvider = { id: string; name: string; href: string };

function parseProviders(payload: unknown): { local: boolean; oidc: OidcProvider[] } {
  const root = toRecord(payload);
  const data = isRecord(root.auth) ? root.auth : root;
  let list: unknown[] = [];
  if (Array.isArray(data.providers)) list = data.providers;
  else if (isRecord(data.providers)) list = Object.entries(data.providers).map(([id, value]) => ({ id, ...(isRecord(value) ? value : { enabled: Boolean(value) }) }));

  const oidc: OidcProvider[] = [];
  for (const entry of list) {
    if (typeof entry === "string") {
      if (entry.toLowerCase().includes("oidc")) {
        oidc.push({ id: entry, name: "OIDC 单点登录", href: "/api/v1/auth/oidc/login" });
      }
      continue;
    }
    const record = toRecord(entry);
    const kind = toText(record.id ?? record.kind ?? record.type ?? record.provider).toLowerCase();
    const name = toText(record.name ?? record.label);
    const enabled = record.enabled === undefined ? kind.includes("oidc") : Boolean(record.enabled);
    if (!enabled) continue;
    if (kind.includes("oidc") || name.toLowerCase().includes("oidc")) {
      const rawHref = optionalText(record.loginUrl ?? record.login_url ?? record.authorizeUrl ?? record.url) ?? "/api/v1/auth/oidc/login";
      const safeHref = rawHref.startsWith("/") || rawHref.startsWith("http://") || rawHref.startsWith("https://")
        ? rawHref
        : "/api/v1/auth/oidc/login";
      oidc.push({ id: optionalText(record.id) ?? "oidc", name: name || "OIDC 单点登录", href: safeHref });
    }
  }
  if (data.oidc === true && oidc.length === 0) {
    oidc.push({ id: "oidc", name: "OIDC 单点登录", href: "/api/v1/auth/oidc/login" });
  }
  return { local: data.local !== false, oidc };
}

function safeNext(raw: string | null): string {
  if (!raw) return "/today";
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\") || /[\u0000-\u001f]/.test(raw)) {
    return "/today";
  }
  try {
    const url = new URL(raw, window.location.origin);
    if (url.origin !== window.location.origin) return "/today";
    if (url.pathname === "/login" || url.pathname.startsWith("/login/")) return "/today";
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return "/today";
  }
}

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [ssoError, setSsoError] = useState<string | null>(null);
  const [emailError, setEmailError] = useState<string | undefined>();
  const [passwordError, setPasswordError] = useState<string | undefined>();

  const providersQuery = useApi<unknown>("/auth/providers", { enabled: true });
  const parsed = useMemo(() => {
    if (!providersQuery.data) return null;
    return parseProviders(providersQuery.data);
  }, [providersQuery.data]);

  useEffect(() => {
    document.title = "登录｜Frontier Signal Radar";
    const code = new URLSearchParams(window.location.search).get("error");
    if (code === "oidc_failed" || code === "dingtalk_error") {
      setSsoError("单点登录未完成，请重试或使用账号密码登录。");
    }
  }, []);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);
    setEmailError(undefined);
    setPasswordError(undefined);
    const trimmedEmail = email.trim();
    let invalid = false;
    if (!trimmedEmail) {
      setEmailError("请输入邮箱");
      invalid = true;
    }
    if (!password) {
      setPasswordError("请输入密码");
      invalid = true;
    }
    if (invalid) return;

    setSubmitting(true);
    try {
      await post<unknown>(
        "/auth/login",
        { email: trimmedEmail, password },
        { skipAuthRedirect: true, skipCsrf: true },
      );
      setPassword("");
      const rawNext = new URLSearchParams(window.location.search).get("next");
      router.replace(safeNext(rawNext));
    } catch (error) {
      const apiError = toApiError(error);
      const emailMessage = fieldError(apiError, "email");
      const passwordMessage = fieldError(apiError, "password");
      if (emailMessage) setEmailError(emailMessage);
      if (passwordMessage) setPasswordError(passwordMessage);
      if (emailMessage || passwordMessage) return;
      if (apiError.status === 401 || apiError.status === 403) {
        setFormError("邮箱或密码错误。");
      } else if (apiError.status === 429) {
        setFormError("尝试次数过多，请稍后再试。");
      } else {
        setFormError(apiErrorMessage(apiError, "登录失败，请稍后重试。"));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="relative grid min-h-screen place-items-center overflow-hidden bg-background px-4 py-10">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-70"
        style={{
          background:
            "radial-gradient(60% 60% at 12% 12%, color-mix(in oklab, var(--primary) 14%, transparent), transparent 65%), radial-gradient(45% 45% at 90% 80%, color-mix(in oklab, var(--neon) 10%, transparent), transparent 70%)",
        }}
      />
      <div className="absolute right-4 top-4 z-10 sm:right-6 sm:top-6">
        <ThemeToggle />
      </div>

      <div className="relative w-full max-w-[420px]">
        <div className="mb-6 flex justify-center">
          <BrandWordmark className="text-[15px]" />
        </div>

        <section className="rounded-3xl border border-border bg-card p-6 shadow-[0_24px_70px_-42px_rgb(20_35_56/0.35)] sm:p-8">
          <h1 className="mb-6 text-[22px] font-semibold leading-8 tracking-[-0.02em] text-foreground">
            登录
          </h1>

          {ssoError ? (
            <InlineAlert variant="danger" title="单点登录未完成" className="mb-5">
              {ssoError}
            </InlineAlert>
          ) : null}

          {formError ? (
            <InlineAlert variant="danger" title="无法登录" className="mb-5">
              {formError}
            </InlineAlert>
          ) : null}

          {parsed?.local === false ? (
            <InlineAlert variant="warning" title="账号密码登录未启用">
              请使用下方可用的登录方式；如无可用方式，请联系管理员。
            </InlineAlert>
          ) : (
            <form onSubmit={handleSubmit} noValidate className="space-y-4">
              <Input
                label="邮箱"
                type="email"
                name="email"
                autoComplete="username"
                inputMode="email"
                value={email}
                onChange={(value) => {
                  setEmail(value);
                  if (emailError) setEmailError(undefined);
                  if (formError) setFormError(null);
                }}
                placeholder="name@example.com"
                error={emailError}
                disabled={submitting}
                leftIcon={<Mail aria-hidden="true" />}
              />

              <Input
                label="密码"
                type={showPassword ? "text" : "password"}
                name="password"
                autoComplete="current-password"
                value={password}
                onChange={(value) => {
                  setPassword(value);
                  if (passwordError) setPasswordError(undefined);
                  if (formError) setFormError(null);
                }}
                placeholder="请输入密码"
                error={passwordError}
                disabled={submitting}
                leftIcon={<LockKeyhole aria-hidden="true" />}
                rightIcon={
                  <button
                    type="button"
                    aria-label={showPassword ? "隐藏密码" : "显示密码"}
                    aria-pressed={showPassword}
                    onClick={() => setShowPassword((value) => !value)}
                    className="inline-flex size-9 items-center justify-center rounded-full text-muted-foreground hover:text-foreground"
                  >
                    {showPassword ? (
                      <EyeOff className="size-4" aria-hidden="true" />
                    ) : (
                      <Eye className="size-4" aria-hidden="true" />
                    )}
                  </button>
                }
              />

              <Button
                type="submit"
                size="lg"
                disabled={submitting}
                className="mt-1 w-full bg-primary text-primary-foreground hover:bg-primary/90"
              >
                {submitting ? "正在登录…" : "登录"}
                {!submitting ? <ArrowRight className="size-4" aria-hidden="true" /> : null}
              </Button>
            </form>
          )}

          {parsed && parsed.oidc.length > 0 ? (
            <>
              <div className="my-6 flex items-center gap-3">
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
                <span className="text-xs text-muted-foreground">其他登录方式</span>
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
              </div>

              <div className="space-y-2.5">
                {parsed.oidc.map((provider) => (
                  <a
                    key={provider.id}
                    href={provider.href}
                    className="flex h-11 w-full items-center justify-center gap-2 rounded-full border border-border bg-background px-4 text-sm font-medium text-foreground transition-colors hover:border-border-strong hover:bg-muted/50"
                  >
                    <Globe2 className="size-4" aria-hidden="true" />
                    使用 {provider.name} 登录
                  </a>
                ))}
              </div>
            </>
          ) : null}
        </section>
      </div>
    </main>
  );
}
