'use client';

import { useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { Link, useRouter } from '@/i18n/navigation';
import { useAuth } from '@/hooks/useAuth';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';

const FEATURE_NUMERALS = ['壹', '贰', '叁', '肆', '伍', '陆'] as const;

export default function HomePage() {
  const { isAuthenticated, isLoading } = useAuth();
  const router = useRouter();
  const tHome = useTranslations('Home');

  useEffect(() => {
    if (isAuthenticated && !isLoading) {
      router.push('/game');
    }
  }, [isAuthenticated, isLoading, router]);

  const features = [
    {
      numeral: FEATURE_NUMERALS[0],
      title: tHome('aiNarrativeTitle'),
      desc: tHome('aiNarrativeDesc'),
      iconBg: 'bg-gold/12 border-gold/25 text-gold',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M9.663 17h4.673M12 3v1m6.364 1.636l-.707.707M21 12h-1M4 12H3m3.343-5.657l-.707-.707m2.828 9.9a5 5 0 117.072 0l-.548.547A3.374 3.374 0 0014 18.469V19a2 2 0 11-4 0v-.531c0-.895-.356-1.754-.988-2.386l-.548-.547z"
        />
      ),
    },
    {
      numeral: FEATURE_NUMERALS[1],
      title: tHome('memoryTitle'),
      desc: tHome('memoryDesc'),
      iconBg: 'bg-jade/12 border-jade/25 text-jade',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z"
        />
      ),
    },
    {
      numeral: FEATURE_NUMERALS[2],
      title: tHome('livingWorldTitle'),
      desc: tHome('livingWorldDesc'),
      iconBg: 'bg-mineral/12 border-mineral/25 text-mineral',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M3.055 11H5a2 2 0 012 2v1a2 2 0 002 2 2 2 0 012 2v2.945M8 3.935V5.5A2.5 2.5 0 0010.5 8h.5a2 2 0 012 2 2 2 0 104 0 2 2 0 012-2h1.064M15 20.488V18a2 2 0 012-2h3.064M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
        />
      ),
    },
    {
      numeral: FEATURE_NUMERALS[3],
      title: tHome('saveSystemTitle'),
      desc: tHome('saveSystemDesc'),
      iconBg: 'bg-gold/12 border-gold/25 text-gold',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"
        />
      ),
    },
    {
      numeral: FEATURE_NUMERALS[4],
      title: tHome('combatTitle'),
      desc: tHome('combatDesc'),
      iconBg: 'bg-cinnabar/12 border-cinnabar/25 text-cinnabar',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664zM21 12a9 9 0 11-18 0 9 9 0 0118 0z"
        />
      ),
    },
    {
      numeral: FEATURE_NUMERALS[5],
      title: tHome('questsTitle'),
      desc: tHome('questsDesc'),
      iconBg: 'bg-jade/12 border-jade/25 text-jade',
      icon: (
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.75}
          d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"
        />
      ),
    },
  ];

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas">
      {/* Hero Section — Ink-Wash Horizon + Live Scroll Showcase */}
      <section className="relative overflow-hidden border-b border-line ink-atmosphere">
        {/* Decorative ink-wash mountain ridges */}
        <svg
          aria-hidden="true"
          viewBox="0 0 1440 260"
          preserveAspectRatio="none"
          className="pointer-events-none absolute inset-x-0 bottom-0 h-44 sm:h-56 w-full text-subtle/50 dark:text-[#151c24]/85"
        >
          <path
            fill="currentColor"
            fillOpacity="0.45"
            d="M0,190 L140,130 L280,168 L440,95 L610,152 L790,72 L960,145 L1120,104 L1290,156 L1440,118 L1440,260 L0,260 Z"
          />
          <path
            fill="currentColor"
            fillOpacity="0.85"
            d="M0,218 L180,165 L350,204 L520,146 L700,195 L890,138 L1080,192 L1260,160 L1440,185 L1440,260 L0,260 Z"
          />
        </svg>

        <div className="relative max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-16 sm:py-24 lg:py-28">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 lg:gap-10 items-center">
            {/* Left Copy & CTA */}
            <div className="lg:col-span-7 text-center lg:text-left">
              <div className="inline-flex items-center gap-2.5 mb-6">
                <span className="seal-badge rounded px-2 py-0.5 text-xs font-semibold">
                  {tHome('brandSeal')}
                </span>
                <Badge variant="default" size="md">
                  {tHome('badge')}
                </Badge>
              </div>

              <h1 className="font-display text-4xl sm:text-5xl lg:text-6xl font-bold text-ink leading-[1.15] tracking-wide mb-6">
                {tHome('title')}
                <span className="block mt-2 text-gold">
                  {tHome('titleHighlight')}
                </span>
              </h1>

              <p className="text-base sm:text-lg text-ink-secondary max-w-2xl mx-auto lg:mx-0 leading-relaxed mb-9">
                {tHome('description')}
              </p>

              <div className="flex flex-col sm:flex-row items-center justify-center lg:justify-start gap-4">
                <Link href="/auth/register" className="w-full sm:w-auto">
                  <Button size="lg" className="w-full sm:w-auto shadow-md">
                    <svg
                      className="w-5 h-5 mr-2"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={1.75}
                        d="M13 10V3L4 14h7v7l9-11h-7z"
                      />
                    </svg>
                    {tHome('startJourney')}
                  </Button>
                </Link>
                <Link href="/auth/login" className="w-full sm:w-auto">
                  <Button size="lg" variant="outline" className="w-full sm:w-auto">
                    {tHome('continueAdventure')}
                  </Button>
                </Link>
              </div>

              <p className="mt-6 text-xs sm:text-sm text-ink-muted tracking-wide">
                {tHome('freeToPlay')}
              </p>
            </div>

            {/* Right Decorative Scroll Showcase */}
            <div className="lg:col-span-5">
              <div className="relative mx-auto max-w-md lg:max-w-none">
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute -inset-4 rounded-3xl bg-gold/8 blur-2xl animate-mist-drift"
                />
                <Card variant="elevated" padding="lg" className="relative overflow-hidden">
                  <div className="flex items-center justify-between pb-4 mb-5 border-b border-line">
                    <div className="flex items-center gap-2">
                      <span className="w-1.5 h-1.5 rotate-45 bg-gold inline-block" aria-hidden="true" />
                      <span className="font-display text-sm font-semibold text-gold tracking-wider">
                        {tHome('previewChapter')}
                      </span>
                    </div>
                    <span className="text-[11px] font-mono text-ink-muted">
                      CH.01
                    </span>
                  </div>

                  <p className="narration-prose text-ink mb-6">
                    {tHome('previewNarration')}
                  </p>

                  <div className="space-y-2.5 pt-4 border-t border-line">
                    <div className="flex items-center gap-2.5 px-3.5 py-2.5 rounded-lg border border-line bg-subtle/50 text-sm text-ink-secondary">
                      <span className="text-gold text-xs" aria-hidden="true">◆</span>
                      <span>{tHome('previewAction1')}</span>
                    </div>
                    <div className="flex items-center gap-2.5 px-3.5 py-2.5 rounded-lg border border-line bg-subtle/50 text-sm text-ink-secondary">
                      <span className="text-gold text-xs" aria-hidden="true">◆</span>
                      <span>{tHome('previewAction2')}</span>
                    </div>
                  </div>

                  <p className="mt-5 text-center text-xs font-display tracking-[0.2em] text-ink-muted">
                    {tHome('previewHint')}
                  </p>
                </Card>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Features Section */}
      <section className="py-20 sm:py-24 bg-canvas">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="text-center mb-14">
            <div className="flex items-center justify-center gap-4 mb-5" aria-hidden="true">
              <span className="h-px w-12 sm:w-20 bg-line-strong" />
              <span className="w-2 h-2 rotate-45 border border-gold/70 bg-gold/20" />
              <span className="h-px w-12 sm:w-20 bg-line-strong" />
            </div>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink mb-4 tracking-wide">
              {tHome('whyPlayTitle')}
            </h2>
            <p className="text-base sm:text-lg text-ink-secondary max-w-2xl mx-auto">
              {tHome('whyPlaySubtitle')}
            </p>
          </div>

          <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-6">
            {features.map((feature) => (
              <Card
                key={feature.numeral}
                className="relative overflow-hidden transition-all duration-200 hover:border-gold/40 hover:-translate-y-0.5"
              >
                <span
                  aria-hidden="true"
                  className="pointer-events-none select-none absolute top-3 right-4 font-display text-5xl font-bold text-gold/10"
                >
                  {feature.numeral}
                </span>
                <div className={`w-11 h-11 rounded-xl border flex items-center justify-center mb-4 ${feature.iconBg}`}>
                  <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    {feature.icon}
                  </svg>
                </div>
                <h3 className="font-display text-xl font-semibold text-ink mb-2">
                  {feature.title}
                </h3>
                <p className="text-sm leading-relaxed text-ink-secondary">
                  {feature.desc}
                </p>
              </Card>
            ))}
          </div>
        </div>
      </section>

      {/* Bottom Ceremonial CTA */}
      <section className="pb-24 pt-6 bg-canvas">
        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8">
          <Card variant="elevated" padding="lg" className="text-center py-12 sm:py-16">
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink mb-4 tracking-wide">
              {tHome('readyToBegin')}
            </h2>
            <p className="text-base sm:text-lg text-ink-secondary max-w-xl mx-auto mb-9 leading-relaxed">
              {tHome('joinPlayers')}
            </p>
            <div className="flex flex-col sm:flex-row items-center justify-center gap-4">
              <Link href="/auth/register">
                <Button size="lg">
                  {tHome('createFreeAccount')}
                </Button>
              </Link>
              <Link href="/auth/login">
                <Button size="lg" variant="outline">
                  {tHome('alreadyHaveAccount')}
                </Button>
              </Link>
            </div>
          </Card>
        </div>
      </section>
    </div>
  );
}
