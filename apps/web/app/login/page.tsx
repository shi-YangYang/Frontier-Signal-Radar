"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Eye,
  EyeOff,
  Fingerprint,
  Globe2,
  KeyRound,
  LockKeyhole,
  Mail,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { BrandMark, BrandWordmark } from "@/components/brand-mark";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { InlineAlert, LoadingBlock, StatusBadge } from "@/components/ui/feedback";
import { Input } from "@/components/ui/form";
import { apiErrorMessage, fieldError, post, toApiError } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { isRecord, optionalText, toRecord, toText } from "@/lib/normalize";

type OidcProvider = { id: string; name: string; href: string };

function parseProviders(payload: unknown): { local: boolean; oidc: OidcProvider[]; loaded: boolean } {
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
  return { local: data.local !== false, oidc, loaded: data.loaded !== false };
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
    document.title = "登录｜前沿雷达";
    const code = new URLSearchParams(window.location.search).get("error");
    if (code === "oidc_failed") {
      setSsoError("单点登录未完成，可能是登录已过期、账号未通过校验或身份提供方暂时不可用。请重试，或使用本地账号登录。");
    } else if (code === "dingtalk_error") {
      setSsoError("钉钉登录未完成，请重试或使用其他登录方式。");
    }
  }, []);

  const showDemoHint =
    process.env.NEXT_PUBLIC_FSR_DEMO === "1" || process.env.NODE_ENV === "development";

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
        setFormError("邮箱或密码不正确，请检查后重试。");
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
    <main className="relative min-h-screen overflow-hidden bg-background">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-70"
        style={{
          background:
            "radial-gradient(60% 60% at 12% 12%, color-mix(in oklab, var(--primary) 14%, transparent), transparent 65%), radial-gradient(45% 45% at 90% 80%, color-mix(in oklab, var(--neon) 10%, transparent), transparent 70%)",
        }}
      />
      <div className="relative mx-auto grid min-h-screen w-full max-w-[1280px] lg:grid-cols-[minmax(0,1.05fr)_minmax(440px,0.95fr)]">
        <section className="hidden flex-col justify-between px-10 py-10 lg:flex xl:px-16">
          <BrandWordmark />
          <div className="my-10 max-w-xl">
            <p className="eyebrow">
              <Sparkles className="size-3.5" aria-hidden="true" />
              可自托管的 AI 前沿情报平台
            </p>
            <h1 className="mt-4 text-[38px] font-semibold leading-[1.18] tracking-[-0.035em] text-foreground">
              把公开信号，变成
              <br />
              可核查的团队判断。
            </h1>
            <p className="mt-5 max-w-lg text-[15px] leading-7 text-muted-foreground">
              从全球来源汇聚事件与证据，回答今天有什么变化、依据在哪里、与工作有什么关系、谁在跟进。
            </p>

            <div className="mt-9 grid gap-3">
              {[
                { icon: ShieldCheck, title: "证据可回溯", text: "每个事实对应来源片段、版本与许可等级" },
                { icon: Sparkles, title: "趋势可复算", text: "按时间窗呈现事件、独立出处与数据缺口" },
                { icon: Fingerprint, title: "结论有责任人", text: "专题、任务与报告保留审阅和修订记录" },
              ].map((item) => {
                const Icon = item.icon;
                return (
                  <div
                    key={item.title}
                    className="flex items-start gap-3 rounded-2xl border border-border/80 bg-card/60 px-4 py-3 backdrop-blur-sm"
                  >
                    <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-[var(--primary)]">
                      <Icon className="size-4" aria-hidden="true" />
                    </span>
                    <div>
                      <p className="text-sm font-semibold text-foreground">{item.title}</p>
                      <p className="mt-0.5 text-[13px] leading-5 text-muted-foreground">{item.text}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="relative h-36 overflow-hidden rounded-2xl border border-border/70 bg-card/50">
            <div className="radar-orbit absolute -bottom-20 right-10 size-64 opacity-70" aria-hidden="true">
              <div className="radar-sweep absolute inset-0 rounded-full bg-[conic-gradient(from_0deg,transparent_0deg,color-mix(in_oklab,var(--primary)_24%,transparent)_55deg,transparent_70deg)]" />
            </div>
            <div className="relative flex h-full flex-col justify-end p-5">
              <p className="text-xs font-medium text-muted-foreground">Frontier-Signal-Radar</p>
              <p className="mt-1 text-sm text-foreground/80">今日有什么变化？依据在哪里？谁在跟进？</p>
            </div>
          </div>
        </section>

        <section className="flex min-h-screen flex-col px-5 py-5 sm:px-8 lg:justify-center lg:py-10">
          <div className="flex items-center justify-between lg:justify-end">
            <BrandWordmark className="lg:hidden" compact />
            <ThemeToggle />
          </div>

          <div className="mx-auto flex w-full max-w-[430px] flex-1 flex-col justify-center py-8 lg:flex-none">
            <div className="rounded-3xl border border-border bg-card p-6 shadow-[0_24px_70px_-42px_rgb(20_35_56/0.35)] sm:p-8">
              <div className="mb-6">
                <div className="radar-orbit mb-4 hidden size-12 lg:inline-grid">
                  <BrandMark size={34} />
                </div>
                <h2 className="text-[22px] font-semibold leading-8 tracking-[-0.02em] text-foreground">
                  登录前沿雷达
                </h2>
                <p className="mt-1.5 text-sm leading-6 text-muted-foreground">
                  使用你的组织账号进入工作台。
                </p>
              </div>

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
                <InlineAlert variant="warning" title="本地账号登录未启用">
                  请使用下方可用的组织登录方式；如无可用方式，请联系管理员。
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
                    placeholder="输入账号密码"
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

              <div className="my-6 flex items-center gap-3">
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
                <span className="text-xs text-muted-foreground">其他登录方式</span>
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
              </div>

              <div className="space-y-2.5">
                {providersQuery.loading && !providersQuery.data ? (
                  <LoadingBlock lines={1} />
                ) : providersQuery.error && !parsed ? (
                  <p className="rounded-xl border border-border bg-muted/40 px-3.5 py-3 text-xs leading-5 text-muted-foreground">
                    登录方式状态暂时无法获取，仍可使用本地账号登录。
                  </p>
                ) : parsed && parsed.oidc.length > 0 ? (
                  parsed.oidc.map((provider) => (
                    <a
                      key={provider.id}
                      href={provider.href}
                      className="flex h-11 w-full items-center justify-center gap-2 rounded-full border border-border bg-background px-4 text-sm font-medium text-foreground transition-colors hover:border-border-strong hover:bg-muted/50"
                    >
                      <Globe2 className="size-4" aria-hidden="true" />
                      使用 {provider.name} 登录
                    </a>
                  ))
                ) : (
                  <div
                    aria-disabled="true"
                    className="flex min-h-11 items-center justify-between gap-3 rounded-full border border-dashed border-border bg-muted/30 px-4 text-sm text-muted-foreground"
                  >
                    <span className="inline-flex items-center gap-2">
                      <KeyRound className="size-4" aria-hidden="true" />
                      企业单点登录（OIDC）
                    </span>
                    <StatusBadge tone="neutral" label="暂未启用" showIcon={false} />
                  </div>
                )}
              </div>

              {showDemoHint ? (
                <p className="mt-5 rounded-xl border border-border/80 bg-muted/45 px-3.5 py-3 text-xs leading-5 text-muted-foreground">
                  演示环境：可使用部署方提供的演示账号登录。正式环境不预置账号或演示数据。
                </p>
              ) : null}

              <p className="mt-6 text-center text-xs leading-5 text-muted-foreground">
                没有账号？请联系团队管理员加入相应范围。
              </p>
            </div>

            <p className="mt-5 text-center text-[11px] leading-5 text-muted-foreground/80">
              登录后可访问的内容取决于你的范围与角色。
            </p>
          </div>
        </section>
      </div>
    </main>
  );
}
