"use client";

import Link from "next/link";
import { BellRing, Compass, FileText, Inbox, RefreshCw, Sparkles } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/beui";
import { buttonClass } from "@/lib/ui";
import { PageHeader, PageStack } from "@/components/ui/page";

const STEPS = [
  {
    step: "01",
    title: "先看消息",
    text: "打开「消息轮询」查看哪些来源正在抓取；还没有消息时点击「立即轮询」。",
    href: "/polling",
    action: "查看消息轮询",
    icon: RefreshCw,
  },
  {
    step: "02",
    title: "挑出重点",
    text: "在「动态」浏览收到的消息，收藏重要内容；在「关注」添加想持续跟踪的专题或关键词。",
    href: "/feed",
    action: "打开动态",
    icon: Inbox,
  },
  {
    step: "03",
    title: "设好提醒",
    text: "在「规则」选择关心的条件，先预演近 7 天命中情况，再决定是否启用通知。",
    href: "/rules",
    action: "设置规则",
    icon: BellRing,
  },
  {
    step: "04",
    title: "形成结论",
    text: "需要直接答案时用「问答」；需要沉淀报告时到「报告」新建草稿并提交审核。",
    href: "/ask",
    action: "开始问答",
    icon: Sparkles,
  },
];

const PLACES = [
  { href: "/today", title: "今日", text: "今天最重要的变化和待办", icon: Compass },
  { href: "/polling", title: "消息轮询", text: "看抓取进度和刚收到的消息", icon: RefreshCw },
  { href: "/feed", title: "动态", text: "浏览全部消息与事件", icon: Inbox },
  { href: "/reports", title: "报告", text: "把研究结果写成可分享的报告", icon: FileText },
];

export default function GuidePage() {
  return (
    <PageStack>
      <PageHeader eyebrow="新手指南" title="使用指南" />

      <Card size="compact" className="radar-canvas">
        <CardContent className="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
          <div>
            <p className="text-base font-semibold text-foreground">第一次使用？按下面 4 步开始</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link href="/polling" className={buttonClass("primary", "sm")}>查看消息轮询</Link>
            <Link href="/today" className={buttonClass("secondary", "sm")}>打开今日</Link>
          </div>
        </CardContent>
      </Card>

      <section className="grid gap-3 md:grid-cols-2" aria-label="快速上手">
        {STEPS.map((item) => {
          const Icon = item.icon;
          return (
            <Card key={item.step} size="compact" className="gap-3">
              <CardHeader className="px-4 sm:px-5">
                <div className="flex items-center gap-2.5">
                  <span className="num grid size-8 shrink-0 place-items-center rounded-full bg-primary/10 text-xs font-semibold text-[var(--primary)]">
                    {item.step}
                  </span>
                  <CardTitle as="h2" className="flex items-center gap-2 text-base font-semibold">
                    <Icon className="size-4 text-[var(--primary)]" aria-hidden="true" />
                    {item.title}
                  </CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 px-4 sm:px-5">
                <p className="text-sm leading-6 text-muted-foreground">{item.text}</p>
                <Link href={item.href} className="link text-sm">{item.action}</Link>
              </CardContent>
            </Card>
          );
        })}
      </section>

      <section className="space-y-3" aria-labelledby="guide-places-heading">
        <h2 id="guide-places-heading" className="text-base font-semibold text-foreground">四个常用入口</h2>
        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          {PLACES.map((place) => {
            const Icon = place.icon;
            return (
              <Link key={place.href} href={place.href} className="metric-tile">
                <span className="flex items-center gap-2 text-sm font-semibold text-foreground">
                  <Icon className="size-4 text-[var(--primary)]" aria-hidden="true" />
                  {place.title}
                </span>
                <span className="text-xs leading-5 text-muted-foreground">{place.text}</span>
              </Link>
            );
          })}
        </div>
      </section>
    </PageStack>
  );
}
