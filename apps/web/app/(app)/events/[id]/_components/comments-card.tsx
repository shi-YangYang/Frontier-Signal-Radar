"use client";

import { useId, useState, type FormEvent } from "react";
import { MessageSquareText, Send } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { InlineAlert } from "@/components/ui/feedback";
import { FormField, Textarea } from "@/components/ui/form";
import { apiErrorMessage, fieldError, isApiError, post, toApiError, type ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { isRecord, toRecord, toText, type AnyRecord } from "@/lib/normalize";

function commentAuthor(comment: AnyRecord): string {
  const author = toRecord(comment.author);
  return toText(
    comment.authorName ??
      comment.author_name ??
      author.displayName ??
      author.display_name ??
      author.name ??
      comment.authorId ??
      comment.author_id,
    "成员",
  );
}

export function CommentsCard({
  eventId,
  comments,
  onPosted,
}: {
  eventId: string;
  comments: AnyRecord[];
  onPosted: () => Promise<void> | void;
}) {
  const formId = useId();
  const [body, setBody] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [bodyError, setBodyError] = useState<string | undefined>();

  const visibleComments = comments.filter((comment) => !comment.deletedAt && !comment.deleted_at);
  const deletedComments = comments.filter((comment) => comment.deletedAt || comment.deleted_at);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    setBodyError(undefined);
    const trimmed = body.trim();
    if (!trimmed) {
      setBodyError("请输入评论内容");
      return;
    }
    if (trimmed.length > 4000) {
      setBodyError("评论内容过长，请精简到 4000 字以内");
      return;
    }
    setSubmitting(true);
    try {
      const payload = { body: trimmed };
      try {
        await post(`/events/${encodeURIComponent(eventId)}/comments`, payload);
      } catch (err) {
        const apiError = toApiError(err);
        if (isApiError(err) && (apiError.status === 404 || apiError.status === 405)) {
          await post(
            `/comments?objectType=event&objectId=${encodeURIComponent(eventId)}`,
            payload,
          );
        } else {
          throw err;
        }
      }
      setBody("");
      toast.success("评论已发布");
      await onPosted();
    } catch (err) {
      const apiError = toApiError(err);
      setError(apiError);
      setBodyError(fieldError(apiError, "body"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="flex-row items-center gap-2 px-4 sm:px-5">
        <span className="grid size-8 place-items-center rounded-full bg-muted text-muted-foreground">
          <MessageSquareText className="size-4" aria-hidden="true" />
        </span>
        <div>
          <CardTitle as="h2" className="text-base font-semibold">
            讨论
          </CardTitle>
          <p className="text-xs text-muted-foreground">
            {visibleComments.length} 条评论 · 仅当前范围内可见
          </p>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 px-4 sm:px-5">
        {visibleComments.length === 0 && deletedComments.length === 0 ? (
          <p className="text-sm leading-6 text-muted-foreground">
            还没有评论。可以补充判断、提出反例或说明需要核实的点。
          </p>
        ) : (
          <ul className="space-y-3">
            {comments.map((comment, index) => {
              const deleted = Boolean(comment.deletedAt || comment.deleted_at);
              const text = toText(comment.body ?? comment.text ?? comment.content);
              const createdAt = comment.createdAt ?? comment.created_at;
              const editedAt = comment.editedAt ?? comment.edited_at;
              return (
                <li
                  key={toText(comment.id, `comment-${index}`)}
                  className="rounded-xl border border-border/75 bg-background/55 px-3.5 py-3"
                >
                  {deleted ? (
                    <p className="text-sm italic text-muted-foreground">该评论已删除。</p>
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-foreground">
                          {commentAuthor(comment)}
                        </span>
                        <span className="flex items-center gap-2 text-xs text-muted-foreground">
                          {editedAt ? <span>已编辑</span> : null}
                          <time>{fmtDateTime(createdAt)}</time>
                        </span>
                      </div>
                      <p className="prose-fragment mt-2 text-sm text-foreground/90">{text}</p>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        <form onSubmit={submit} className="space-y-3 border-t border-border pt-4">
          {error ? (
            <InlineAlert variant="danger" title="评论未发布">
              {error.status === 403
                ? "当前账号无权在该事件下评论。"
                : isRecord(toRecord(error.details))
                  ? apiErrorMessage(error, "评论发布失败，请稍后重试。")
                  : apiErrorMessage(error, "评论发布失败，请稍后重试。")}
            </InlineAlert>
          ) : null}
          <FormField
            htmlFor={formId}
            label="添加评论"
            error={bodyError}
            hint="请勿在评论中粘贴敏感凭据或未获准公开的内部材料。"
          >
            <Textarea
              id={formId}
              value={body}
              rows={3}
              maxLength={4000}
              placeholder="写下你的判断、依据或需要进一步核实的问题…"
              onChange={(event) => {
                setBody(event.target.value);
                if (bodyError) setBodyError(undefined);
              }}
              disabled={submitting}
            />
          </FormField>
          <div className="flex justify-end">
            <Button type="submit" size="sm" disabled={submitting}>
              <Send className="size-3.5" aria-hidden="true" />
              {submitting ? "正在发布…" : "发布评论"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
