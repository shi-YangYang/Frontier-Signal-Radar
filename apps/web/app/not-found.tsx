import Link from "next/link";
import { Compass } from "lucide-react";
import { buttonClass } from "@/lib/ui";

export default function NotFound() {
  return (
    <main className="grid min-h-screen place-items-center px-6 py-16">
      <div className="w-full max-w-lg rounded-2xl border border-border bg-card p-8 text-center shadow-sm">
        <div className="mx-auto mb-5 grid size-12 place-items-center rounded-full bg-primary/10 text-primary">
          <Compass className="size-5" aria-hidden="true" />
        </div>
        <p className="eyebrow justify-center">404 · 未找到页面</p>
        <h1 className="mt-2 text-xl font-semibold">这里没有可查看的内容</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          页面可能已移动、被撤回，或当前账号无权访问。
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <Link href="/today" className={buttonClass("primary", "md")}>
            返回今日
          </Link>
          <Link href="/search" className={buttonClass("secondary", "md")}>
            前往搜索
          </Link>
        </div>
      </div>
    </main>
  );
}
