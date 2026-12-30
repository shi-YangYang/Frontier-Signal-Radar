import { cn } from "@/lib/ui";

export function BrandMark({
  size = 36,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <svg
      viewBox="0 0 48 48"
      width={size}
      height={size}
      className={cn("shrink-0", className)}
      role="img"
      aria-label="前沿雷达"
    >
      <defs>
        <linearGradient id="fsr-brand-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#0b67df" />
          <stop offset="1" stopColor="#073b85" />
        </linearGradient>
      </defs>
      <rect width="48" height="48" rx="13" fill="url(#fsr-brand-bg)" />
      <circle cx="24" cy="24" r="15" fill="none" stroke="#fff" strokeOpacity=".22" />
      <circle cx="24" cy="24" r="9" fill="none" stroke="#fff" strokeOpacity=".4" />
      <path d="M24 24 22 9a15 15 0 0 1 13.6 8.2Z" fill="#fff" fillOpacity=".15" />
      <path d="M24 24 36 16" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" />
      <circle cx="24" cy="24" r="3" fill="#fff" />
      <circle cx="34.4" cy="29.2" r="2" fill="#8ed8ff" />
    </svg>
  );
}

export function BrandWordmark({
  compact = false,
  className,
}: {
  compact?: boolean;
  className?: string;
}) {
  return (
    <div className={cn("flex min-w-0 items-center gap-2.5", className)}>
      <BrandMark size={compact ? 30 : 34} />
      <div className="min-w-0 leading-none">
        <p className="truncate text-[15px] font-semibold tracking-tight text-foreground">
          前沿雷达
        </p>
        {!compact ? (
          <p className="mt-1 truncate text-[10px] font-medium tracking-[0.08em] text-muted-foreground">
            FRONTIER SIGNAL RADAR
          </p>
        ) : null}
      </div>
    </div>
  );
}
