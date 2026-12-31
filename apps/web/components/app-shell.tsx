"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  useEffect,
  useRef,
  useState,
  type ComponentType,
  type ReactNode,
} from "react";
import {
  Activity,
  Bell,
  Bookmark,
  Building2,
  BookOpen,
  ChevronDown,
  Compass,
  Crosshair,
  Eye,
  FileText,
  FolderKanban,
  LogOut,
  Menu,
  Radar,
  Radio,
  RefreshCw,
  Rss,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  SquareCheckBig,
  TrendingUp,
  UserRound,
  Users,
  Workflow,
  X,
} from "lucide-react";
import { BrandMark, BrandWordmark } from "@/components/brand-mark";
import { useSession } from "@/components/providers";
import { Shortcuts } from "@/components/shortcuts";
import { ThemeToggle } from "@/components/theme-toggle";
import { Drawer, Input } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/feedback";
import { FieldSelect } from "@/components/ui/form";
import { useApi } from "@/lib/hooks";
import { ROLE_LABELS, SCOPE_KIND_LABELS } from "@/lib/labels";
import { optionalNumber, toRecord } from "@/lib/normalize";
import { cn } from "@/lib/ui";

type NavItem = {
  href: string;
  label: string;
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" }>;
};

type NavGroup = { title: string; items: NavItem[] };

const NAV_GROUPS: NavGroup[] = [
  {
    title: "开始",
    items: [
      { href: "/today", label: "今日", icon: Radar },
      { href: "/feed", label: "动态", icon: Radio },
      { href: "/polling", label: "消息轮询", icon: RefreshCw },
      { href: "/guide", label: "使用指南", icon: BookOpen },
    ],
  },
  {
    title: "研究",
    items: [
      { href: "/trends", label: "趋势", icon: TrendingUp },
      { href: "/competitors", label: "竞品", icon: Crosshair },
      { href: "/entities", label: "实体", icon: Building2 },
      { href: "/topics", label: "专题", icon: FolderKanban },
      { href: "/ask", label: "问答", icon: Sparkles },
    ],
  },
  {
    title: "协作",
    items: [
      { href: "/team", label: "团队", icon: Users },
      { href: "/tasks", label: "任务", icon: SquareCheckBig },
      { href: "/reports", label: "报告", icon: FileText },
      { href: "/inbox", label: "通知", icon: Bell },
      { href: "/rules", label: "规则", icon: Workflow },
    ],
  },
  {
    title: "个人",
    items: [
      { href: "/watch", label: "关注", icon: Eye },
      { href: "/me#collections", label: "收藏", icon: Bookmark },
      { href: "/submit", label: "提交", icon: Send },
      { href: "/me", label: "我的", icon: UserRound },
    ],
  },
];

const ADMIN_GROUP: NavGroup = {
  title: "管理",
  items: [
    { href: "/admin/review", label: "内容治理", icon: ShieldCheck },
    { href: "/admin/sources", label: "来源管理", icon: Rss },
    { href: "/admin/settings", label: "系统设置", icon: Settings2 },
    { href: "/admin/ops", label: "运行中心", icon: Activity },
  ],
};

const MOBILE_NAV = [
  { href: "/today", label: "今日", icon: Radar, match: ["/today"] },
  { href: "/feed", label: "动态", icon: Radio, match: ["/feed", "/events"] },
  { href: "/polling", label: "轮询", icon: RefreshCw, match: ["/polling"] },
  {
    href: "/trends",
    label: "研究",
    icon: Compass,
    match: ["/trends", "/competitors", "/entities", "/topics", "/ask"],
  },
  { href: "/me", label: "我的", icon: UserRound, match: ["/me", "/watch", "/submit"] },
];

function matchesPath(pathname: string, path: string) {
  return pathname === path || pathname.startsWith(`${path}/`);
}

function isNavActive(item: NavItem, pathname: string, hash: string): boolean {
  const [path, anchor] = item.href.split("#");
  if (path === "/me") {
    if (anchor) return pathname === "/me" && hash === `#${anchor}`;
    return pathname === "/me" && hash !== "#collections";
  }
  if (path === "/today" || path === "/feed") return pathname === path;
  return matchesPath(pathname, path);
}

function readHash(): string {
  if (typeof window === "undefined") return "";
  return window.location.hash;
}

function NavSections({
  pathname,
  hash,
  canAdmin,
  onNavigate,
}: {
  pathname: string;
  hash: string;
  canAdmin: boolean;
  onNavigate?: () => void;
}) {
  const groups = canAdmin ? [...NAV_GROUPS, ADMIN_GROUP] : NAV_GROUPS;
  const activeGroupTitle =
    groups.find((group) => group.items.some((item) => isNavActive(item, pathname, hash)))?.title ?? "";
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() =>
    activeGroupTitle ? { [activeGroupTitle]: true } : {},
  );

  useEffect(() => {
    if (!activeGroupTitle) return;
    setOpenGroups((current) => (current[activeGroupTitle] ? current : { ...current, [activeGroupTitle]: true }));
  }, [activeGroupTitle]);

  return (
    <nav className="flex flex-col gap-2.5" aria-label="主导航">
      {groups.map((group, groupIndex) => (
        <div key={group.title} className="border-b border-border/60 pb-2 last:border-b-0">
          <button
            type="button"
            className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[11px] font-semibold tracking-[0.12em] text-muted-foreground/85 transition-colors hover:bg-muted/60 hover:text-foreground"
            aria-expanded={Boolean(openGroups[group.title])}
            aria-controls={`nav-group-${groupIndex}`}
            onClick={() =>
              setOpenGroups((current) => ({ ...current, [group.title]: !current[group.title] }))
            }
          >
            <span>{group.title}</span>
            <ChevronDown
              className={cn(
                "size-3.5 shrink-0 transition-transform",
                openGroups[group.title] ? "rotate-0" : "-rotate-90",
              )}
              aria-hidden="true"
            />
          </button>
          {openGroups[group.title] ? (
            <ul id={`nav-group-${groupIndex}`} className="mt-1 space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = isNavActive(item, pathname, hash);
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      className="nav-link"
                      data-active={active ? "true" : "false"}
                      aria-current={active ? "page" : undefined}
                      onClick={onNavigate}
                    >
                      <Icon className="size-4 shrink-0" aria-hidden="true" />
                      <span className="truncate">{item.label}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ))}
    </nav>
  );
}

function unreadCountOf(data: unknown, meta: Record<string, unknown>): number {
  const record = toRecord(data);
  const direct = optionalNumber(
    record.unreadCount ?? record.unread_count ?? record.unread ?? meta.unreadCount,
  );
  if (direct !== null) return direct;
  const items = Array.isArray(record.items) ? record.items : [];
  return items.length;
}

function NotificationBell() {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const bump = () => setVersion((value) => value + 1);
    window.addEventListener("fsr:inbox-changed", bump);
    return () => window.removeEventListener("fsr:inbox-changed", bump);
  }, []);
  const { data, meta } = useApi<unknown>("/inbox?unread=true&limit=1", { refreshKey: version });
  const count = data ? unreadCountOf(data, meta as Record<string, unknown>) : 0;
  return (
    <Link
      href="/inbox"
      aria-label={count > 0 ? `通知，${count} 条未读` : "通知"}
      className="relative inline-flex size-9 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
    >
      <Bell className="size-[18px]" aria-hidden="true" />
      {count > 0 ? (
        <span className="num absolute -right-0.5 -top-0.5 grid min-w-4 place-items-center rounded-full bg-primary px-1 text-[10px] font-semibold leading-4 text-primary-foreground">
          {count > 99 ? "99+" : count}
        </span>
      ) : null}
    </Link>
  );
}

function AvatarMenu() {
  const { user, isAdmin, canAdmin, logout } = useSession();
  const [open, setOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const name = user?.displayName ?? "当前用户";
  const initialsText = /[\u4e00-\u9fff]/.test(name) ? name.slice(0, 2) : name.slice(0, 2).toUpperCase();
  const roles = (user?.roles ?? []).map((role) => ROLE_LABELS[role] ?? role);

  const handleLogout = async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    await logout();
  };

  return (
    <div className="relative" ref={rootRef}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="账号菜单"
        className="inline-flex items-center gap-1.5 rounded-full p-0.5 pr-1.5 transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        <span className="grid size-8 place-items-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">
          {initialsText}
        </span>
        <ChevronDown className="size-3.5 text-muted-foreground" aria-hidden="true" />
      </button>

      {open ? (
        <div
          role="menu"
          className="glass absolute right-0 top-[calc(100%+10px)] z-50 w-60 overflow-hidden rounded-2xl bg-card p-1.5"
        >
          <div className="border-b border-border/70 px-3 py-2.5">
            <p className="truncate text-sm font-semibold text-foreground">{name}</p>
            <p className="truncate text-xs text-muted-foreground">{user?.email ?? "未提供邮箱"}</p>
            {roles.length ? (
              <p className="mt-1 truncate text-[11px] text-muted-foreground">{roles.join(" · ")}</p>
            ) : null}
          </div>
          <div className="py-1">
            <Link
              href="/me"
              role="menuitem"
              onClick={() => setOpen(false)}
              className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-foreground hover:bg-muted"
            >
              <UserRound className="size-4 text-muted-foreground" aria-hidden="true" />
              个人中心
            </Link>
            <Link
              href="/guide"
              role="menuitem"
              onClick={() => setOpen(false)}
              className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-foreground hover:bg-muted"
            >
              <BookOpen className="size-4 text-muted-foreground" aria-hidden="true" />
              使用指南
            </Link>
            {canAdmin ? (
              <Link
                href={isAdmin ? "/admin/review" : "/admin/ops"}
                role="menuitem"
                onClick={() => setOpen(false)}
                className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-foreground hover:bg-muted"
              >
                <ShieldCheck className="size-4 text-muted-foreground" aria-hidden="true" />
                管理入口
              </Link>
            ) : null}
            <Link
              href="/start"
              role="menuitem"
              onClick={() => setOpen(false)}
              className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-foreground hover:bg-muted"
            >
              <Compass className="size-4 text-muted-foreground" aria-hidden="true" />
              新手引导
            </Link>
          </div>
          <div className="border-t border-border/70 pt-1">
            <button
              type="button"
              role="menuitem"
              onClick={() => void handleLogout()}
              disabled={loggingOut}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm text-foreground hover:bg-muted disabled:opacity-60"
            >
              <LogOut className="size-4 text-muted-foreground" aria-hidden="true" />
              {loggingOut ? "正在退出…" : "退出登录"}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function FullPageLoading({ label }: { label: string }) {
  return (
    <div className="grid min-h-screen place-items-center px-6">
      <div className="flex flex-col items-center gap-4 text-center" role="status" aria-live="polite">
        <div className="radar-orbit size-16">
          <BrandMark size={44} />
        </div>
        <div>
          <p className="text-sm font-semibold text-foreground">Frontier Signal Radar</p>
          <p className="mt-1 text-xs text-muted-foreground">{label}</p>
        </div>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { me, user, scopes, scopeId, setScopeId, loading, error, refresh, canAdmin } = useSession();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [hash, setHash] = useState("");
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const update = () => setHash(readHash());
    update();
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, [pathname]);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  if (!me) {
    if (loading) return <FullPageLoading label="正在确认登录状态…" />;
    if (error?.status === 401) return null;
    return (
      <div className="grid min-h-screen place-items-center px-4">
        <div className="w-full max-w-md space-y-4">
          <BrandWordmark className="justify-center" />
          <ErrorState error={error} title="暂时无法进入工作台" onRetry={() => void refresh()} />
          <div className="text-center">
            <Link href="/login" className="link text-sm">
              重新登录
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const scopeOptions = scopes.map((scope) => ({
    value: scope.id,
    label: scope.name,
  }));
  const activeScope = scopeId || scopeOptions[0]?.value || "";

  const submitSearch = (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = query.trim();
    router.push(trimmed ? `/search?q=${encodeURIComponent(trimmed)}` : "/search");
  };

  return (
    <div className="min-h-screen bg-background">
      <Shortcuts />

      {/* Desktop sidebar — 224px */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[224px] flex-col border-r border-border/80 bg-card/75 backdrop-blur-xl md:flex">
        <div className="flex h-16 shrink-0 items-center border-b border-border/70 px-5">
          <Link href="/today" className="rounded-lg" aria-label="Frontier Signal Radar">
            <BrandWordmark />
          </Link>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-4">
          <NavSections pathname={pathname} hash={hash} canAdmin={canAdmin} />
        </div>
        <div className="border-t border-border/70 p-3">
          <div className="flex items-center gap-2.5 rounded-xl px-2 py-2">
            <span className="grid size-8 shrink-0 place-items-center rounded-full bg-primary/10 text-[11px] font-semibold text-[var(--primary)]">
              {user?.displayName ? (/[\u4e00-\u9fff]/.test(user.displayName) ? user.displayName.slice(0, 2) : user.displayName.slice(0, 2).toUpperCase()) : "我"}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-foreground">
                {user?.displayName ?? "当前用户"}
              </p>
              <p className="truncate text-[11px] text-muted-foreground">
                {user?.roles?.length
                  ? user.roles.map((role) => ROLE_LABELS[role] ?? role).join(" · ")
                  : "成员"}
              </p>
            </div>
          </div>
        </div>
      </aside>

      <div className="md:pl-[224px]">
        {/* Topbar — 64px */}
        <header className="glass sticky top-0 z-30 flex h-16 items-center gap-2 border-x-0 border-t-0 border-b border-border/80 bg-background/80 px-3 sm:gap-3 sm:px-5 md:px-6">
          <Button
            variant="ghost"
            size="icon"
            className="md:hidden"
            aria-label="打开导航"
            onClick={() => setMobileOpen(true)}
          >
            <Menu className="size-5" aria-hidden="true" />
          </Button>

          {scopeOptions.length > 0 ? (
            <div className="hidden w-[150px] shrink-0 sm:block lg:w-[176px]">
              <FieldSelect
                value={activeScope}
                onValueChange={setScopeId}
                options={scopeOptions}
                ariaLabel="当前范围"
                className="[&_button]:h-9 [&_button]:rounded-full [&_button]:bg-card/80 [&_button]:px-3 [&_button]:text-xs"
              />
            </div>
          ) : (
            <span className="hidden shrink-0 items-center rounded-full border border-border bg-card/80 px-3 py-1.5 text-xs text-muted-foreground sm:inline-flex">
              个人范围
            </span>
          )}

          <form onSubmit={submitSearch} className="mx-auto min-w-0 max-w-md flex-1" role="search">
            <Input
              ref={searchRef}
              id="global-search"
              value={query}
              onChange={setQuery}
              placeholder="搜索事件、实体或主题"
              aria-label="全局搜索"
              autoComplete="off"
              leftIcon={<Search aria-hidden="true" />}
              rightIcon={
                <span className="keycap mr-1.5 hidden lg:inline-flex" aria-hidden="true">
                  /
                </span>
              }
              classNames={{
                root: "gap-0",
                field: "h-9 rounded-full border-border bg-card/80",
                input: "pr-10 text-sm",
                leftIcon: "left-3",
                rightIcon: "right-2",
              }}
            />
          </form>

          <div className="ml-auto flex shrink-0 items-center gap-0.5 sm:gap-1">
            <NotificationBell />
            <ThemeToggle />
            <AvatarMenu />
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1480px] px-4 pb-[calc(88px+env(safe-area-inset-bottom))] pt-5 md:px-6 md:pb-8 md:pt-6">
          {children}
        </main>
      </div>

      {/* Mobile sidebar drawer */}
      <Drawer
        open={mobileOpen}
        onOpenChange={setMobileOpen}
        side="left"
        ariaLabel="主导航"
        labels={{ close: "关闭导航" }}
        className="w-[280px] max-w-[86vw] p-0"
      >
        <div className="flex h-16 shrink-0 items-center justify-between border-b border-border/70 px-4">
          <BrandWordmark compact />
          <Button variant="ghost" size="icon" aria-label="关闭导航" onClick={() => setMobileOpen(false)}>
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>
        {scopeOptions.length > 0 ? (
          <div className="border-b border-border/70 px-4 py-3">
            <FieldSelect
              value={activeScope}
              onValueChange={setScopeId}
              options={scopeOptions}
              label="当前范围"
              className="[&_button]:h-9 [&_button]:rounded-full [&_button]:bg-card [&_button]:text-xs"
            />
            {scopes.find((scope) => scope.id === activeScope) ? (
              <p className="mt-1.5 px-1 text-[11px] text-muted-foreground">
                {SCOPE_KIND_LABELS[scopes.find((scope) => scope.id === activeScope)?.kind ?? ""] ?? "范围"}
              </p>
            ) : null}
          </div>
        ) : null}
        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-4">
          <NavSections
            pathname={pathname}
            hash={hash}
            canAdmin={canAdmin}
            onNavigate={() => setMobileOpen(false)}
          />
        </div>
      </Drawer>

      {/* Mobile bottom navigation (<768px) */}
      <nav
        aria-label="移动端导航"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-border/80 bg-card/92 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl md:hidden"
      >
        {MOBILE_NAV.map((item) => {
          const Icon = item.icon;
          const active = item.match.some((path) => matchesPath(pathname, path));
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex min-h-16 flex-col items-center justify-center gap-1 px-2 text-[11px] font-medium transition-colors",
                active ? "text-[var(--primary)]" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon className="size-[19px]" aria-hidden="true" />
              {item.label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
