'use client';

import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/Badge';

interface NarrationPanelProps {
  narration: string;
  isStreaming: boolean;
  isComplete?: boolean;
  streamingDuration?: number;
  streamingProgress?: number;
  stageLabel?: string | null;
  fallbackNotice?: string | null;
  isViewingHistory?: boolean;
  onReturnToLatest?: () => void;
}

function TypingIndicator() {
  return (
    <div className="flex items-center gap-2 py-2">
      <span className="w-2 h-2 bg-gold rounded-full animate-typing-dot-1" />
      <span className="w-2 h-2 bg-gold rounded-full animate-typing-dot-2" />
      <span className="w-2 h-2 bg-gold rounded-full animate-typing-dot-3" />
    </div>
  );
}

function StreamingCursor() {
  return (
    <span className="inline-block w-0.5 h-5 align-middle bg-gold ml-1 animate-streaming-cursor" />
  );
}

function StreamingBadge({ duration }: { duration: number }) {
  const formatDuration = (seconds: number) => {
    if (seconds < 60) return `${seconds}s`;
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  };

  return (
    <Badge variant="success" size="sm" className="animate-streaming-indicator">
      <span className="flex items-center gap-1.5">
        <span className="w-1.5 h-1.5 bg-jade rounded-full" />
        {formatDuration(duration)}
      </span>
    </Badge>
  );
}

function CharacterCount({ count }: { count: number }) {
  return (
    <span className="text-xs text-ink-muted tabular-nums font-mono">
      {count.toLocaleString()} 字符
    </span>
  );
}

export function NarrationPanel({
  narration,
  isStreaming,
  isComplete = false,
  streamingDuration = 0,
  streamingProgress,
  stageLabel,
  fallbackNotice,
  isViewingHistory = false,
  onReturnToLatest,
}: NarrationPanelProps) {
  const t = useTranslations('Game');
  const charCount = narration.length;
  const showTypingIndicator = isStreaming && !narration;
  const showStreamingContent = isStreaming && narration;
  const showCompletedContent = !isStreaming && narration;
  const showPlaceholder = !isStreaming && !narration;

  return (
    <div
      data-testid="narration-panel"
      className="relative bg-scroll rounded-2xl border border-line-strong scroll-frame p-6 sm:p-8 min-h-[260px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 pb-4 mb-5 border-b border-line">
        <div className="flex items-center gap-2.5">
          <span className="w-1.5 h-1.5 rotate-45 bg-gold inline-block" aria-hidden="true" />
          <h3 className="text-sm font-display font-semibold tracking-wider text-gold">
            {t('narration')}
          </h3>
          {isViewingHistory && (
            <Badge variant="warning" size="sm">
              {t('viewingHistoryBanner')}
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-2">
          {isViewingHistory && onReturnToLatest && (
            <button
              type="button"
              onClick={onReturnToLatest}
              className="px-2.5 py-1 rounded-full border border-gold/40 bg-gold/10 text-xs font-medium text-gold hover:bg-gold/20 transition-colors cursor-pointer"
            >
              {t('returnToLatest')}
            </button>
          )}
          {isStreaming && <StreamingBadge duration={streamingDuration} />}
        </div>
      </div>

      {showTypingIndicator && (
        <div className="flex flex-col items-center justify-center py-10 gap-3">
          <TypingIndicator />
          <span className="text-sm text-ink-secondary font-display tracking-wide">
            {stageLabel || t('processingTurn')}
          </span>
        </div>
      )}

      {fallbackNotice && (
        <div className="mb-4 px-3.5 py-2.5 rounded-xl bg-gold/10 border border-gold/30">
          <p className="text-sm text-gold">
            {fallbackNotice}
          </p>
        </div>
      )}

      {showStreamingContent && (
        <div className="max-w-none">
          <p className="narration-prose text-ink whitespace-pre-wrap">
            {narration}
            <StreamingCursor />
          </p>
          <div className="flex items-center justify-between mt-5 pt-3 border-t border-line">
            <CharacterCount count={charCount} />
            {streamingProgress !== undefined && (
              <span className="text-xs text-ink-muted font-mono tabular-nums">
                {streamingProgress}%
              </span>
            )}
          </div>
        </div>
      )}

      {showCompletedContent && (
        <div className={`max-w-none ${isComplete ? 'animate-fade-in-narration' : ''}`}>
          <p className="narration-prose text-ink whitespace-pre-wrap">
            {narration}
          </p>
        </div>
      )}

      {showPlaceholder && (
        <div className="flex items-center justify-center py-12">
          <p className="font-display text-base text-ink-muted italic tracking-wide">
            {t('enterActionToBegin')}
          </p>
        </div>
      )}
    </div>
  );
}
