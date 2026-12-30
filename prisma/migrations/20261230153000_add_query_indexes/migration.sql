-- CreateIndex
CREATE INDEX IF NOT EXISTS "x_posts_raw_detected_at_idx" ON "x_posts_raw"("detected_at");
CREATE INDEX IF NOT EXISTS "x_posts_raw_posted_at_idx" ON "x_posts_raw"("posted_at");
CREATE INDEX IF NOT EXISTS "delivery_events_created_at_idx" ON "delivery_events"("created_at");
CREATE INDEX IF NOT EXISTS "delivery_events_target_key_status_idx" ON "delivery_events"("target_key", "status");
CREATE INDEX IF NOT EXISTS "delivery_targets_created_at_idx" ON "delivery_targets"("created_at");
CREATE INDEX IF NOT EXISTS "source_packs_sort_order_created_at_idx" ON "source_packs"("sort_order", "created_at");
