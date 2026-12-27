'use client';

import React, { useState } from 'react';
import { Link, usePathname, useRouter } from '@/i18n/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { useAuth } from '@/hooks/useAuth';
import { Button } from '@/components/ui/Button';
import { Badge } from '@/components/ui/Badge';
import { ThemeToggle } from '@/components/ui/ThemeToggle';

export function Navigation() {
  const { user, isAuthenticated, isLoading, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const locale = useLocale();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const t = useTranslations('Navigation');
  const tLang = useTranslations('LanguageSwitcher');

  const isAdmin = user?.is_admin === true;

  const navLinks = [
    { href: '/', label: t('home'), auth: false },
    { href: '/game', label: t('game'), auth: true },
    { href: '/saves', label: t('saves'), auth: true },
    ...(isAdmin
      ? [
          { href: '/admin', label: t('admin'), auth: true },
          { href: '/debug', label: t('debug'), auth: true },
        ]
      : []),
  ];

  const isActive = (href: string) => {
    if (href === '/') return pathname === href;
    return pathname.startsWith(href);
  };

  const switchLocale = (newLocale: string) => {
    router.replace(pathname, { locale: newLocale });
  };

  return (
    <nav className="bg-canvas/85 backdrop-blur-md border-b border-line sticky top-0 z-40">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex justify-between h-16">
          <div className="flex items-center">
            <Link href="/" className="flex items-center gap-2.5 group">
              <div className="w-8 h-8 rounded-md seal-badge text-sm font-bold transition-transform duration-200 group-hover:scale-105">
                卷
              </div>
              <span className="text-lg font-display font-semibold tracking-wide text-ink hidden sm:block">
                RPG Engine
              </span>
            </Link>

            <div className="hidden md:flex items-center ml-8 gap-1">
              {navLinks
                .filter((link) => !link.auth || isAuthenticated)
                .map((link) => (
                  <Link
                    key={link.href}
                    href={link.href}
                    className={`
                      px-3.5 py-2 rounded-lg text-sm font-medium transition-all duration-200 border
                      ${
                        isActive(link.href)
                          ? 'bg-gold/10 text-gold border-gold/25'
                          : 'border-transparent text-ink-secondary hover:text-ink hover:bg-subtle/60'
                      }
                    `}
                  >
                    {link.label}
                    {link.label === t('admin') && (
                      <Badge variant="warning" size="sm" className="ml-2">
                        Admin
                      </Badge>
                    )}
                  </Link>
                ))}
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            <ThemeToggle className="hidden sm:inline-flex" />

            <div
              className="hidden sm:flex items-center p-0.5 rounded-lg border border-line bg-subtle/60"
              data-testid="language-switcher"
            >
              <button
                onClick={() => switchLocale('zh')}
                className={`min-h-[44px] min-w-[44px] sm:min-h-0 sm:min-w-0 sm:px-2.5 sm:py-1 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                  locale === 'zh'
                    ? 'bg-surface text-gold shadow-sm border border-line'
                    : 'text-ink-secondary hover:text-ink border border-transparent'
                }`}
                data-testid="language-switcher-zh"
              >
                {tLang('zh')}
              </button>
              <button
                onClick={() => switchLocale('en')}
                className={`min-h-[44px] min-w-[44px] sm:min-h-0 sm:min-w-0 sm:px-2.5 sm:py-1 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                  locale === 'en'
                    ? 'bg-surface text-gold shadow-sm border border-line'
                    : 'text-ink-secondary hover:text-ink border border-transparent'
                }`}
                data-testid="language-switcher-en"
              >
                {tLang('en')}
              </button>
            </div>

            {isLoading ? (
              <div className="w-20 h-8 bg-subtle rounded-lg animate-pulse" />
            ) : isAuthenticated ? (
              <>
                <div className="hidden sm:flex items-center gap-2 pl-1">
                  <div className="w-8 h-8 rounded-full border border-gold/40 bg-gold/15 flex items-center justify-center">
                    <span className="text-sm font-display font-bold text-gold">
                      {user?.username?.charAt(0).toUpperCase() || 'U'}
                    </span>
                  </div>
                  <span className="text-sm font-medium text-ink-secondary max-w-[120px] truncate">
                    {user?.username}
                  </span>
                </div>
                <Button variant="ghost" size="sm" onClick={logout}>
                  <svg
                    className="w-4 h-4 mr-1"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={1.75}
                      d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"
                    />
                  </svg>
                  {t('logout')}
                </Button>
              </>
            ) : (
              <div className="flex items-center gap-2">
                <Link href="/auth/login" className="hidden sm:block">
                  <Button variant="ghost" size="sm">
                    {t('login')}
                  </Button>
                </Link>
                <Link href="/auth/register">
                  <Button size="sm">{t('register')}</Button>
                </Link>
              </div>
            )}

            <button
              className="md:hidden min-h-[44px] min-w-[44px] flex items-center justify-center rounded-lg text-ink-secondary hover:text-ink hover:bg-subtle transition-colors cursor-pointer"
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              aria-label="Toggle menu"
            >
              {mobileMenuOpen ? (
                <svg
                  className="w-6 h-6"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.75}
                    d="M6 18L18 6M6 6l12 12"
                  />
                </svg>
              ) : (
                <svg
                  className="w-6 h-6"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.75}
                    d="M4 6h16M4 12h16M4 18h16"
                  />
                </svg>
              )}
            </button>
          </div>
        </div>

        {mobileMenuOpen && (
          <div className="md:hidden py-3 border-t border-line">
            <div className="flex flex-col gap-1">
              <div className="flex items-center justify-between px-3 py-2" data-testid="language-switcher-mobile">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-ink-secondary">
                    {tLang('label')}:
                  </span>
                  <button
                    onClick={() => switchLocale('zh')}
                    className={`min-h-[44px] min-w-[44px] px-3 text-xs font-medium rounded-md border transition-colors ${
                      locale === 'zh'
                        ? 'bg-gold/15 text-gold border-gold/30'
                        : 'text-ink-secondary border-line hover:bg-subtle'
                    }`}
                    data-testid="language-switcher-zh"
                  >
                    {tLang('zh')}
                  </button>
                  <button
                    onClick={() => switchLocale('en')}
                    className={`min-h-[44px] min-w-[44px] px-3 text-xs font-medium rounded-md border transition-colors ${
                      locale === 'en'
                        ? 'bg-gold/15 text-gold border-gold/30'
                        : 'text-ink-secondary border-line hover:bg-subtle'
                    }`}
                    data-testid="language-switcher-en"
                  >
                    {tLang('en')}
                  </button>
                </div>
                <ThemeToggle />
              </div>

              {navLinks
                .filter((link) => !link.auth || isAuthenticated)
                .map((link) => (
                  <Link
                    key={link.href}
                    href={link.href}
                    onClick={() => setMobileMenuOpen(false)}
                    className={`
                      px-3 py-2.5 rounded-lg text-sm font-medium transition-colors border
                      ${
                        isActive(link.href)
                          ? 'bg-gold/10 text-gold border-gold/25'
                          : 'border-transparent text-ink-secondary hover:text-ink hover:bg-subtle'
                      }
                    `}
                  >
                    {link.label}
                  </Link>
                ))}
              {!isAuthenticated && (
                <>
                  <Link
                    href="/auth/login"
                    onClick={() => setMobileMenuOpen(false)}
                    className="px-3 py-2.5 rounded-lg text-sm font-medium text-ink-secondary hover:text-ink hover:bg-subtle"
                  >
                    {t('login')}
                  </Link>
                  <Link
                    href="/auth/register"
                    onClick={() => setMobileMenuOpen(false)}
                    className="px-3 py-2.5 rounded-lg text-sm font-medium text-gold hover:bg-gold/10"
                  >
                    {t('register')}
                  </Link>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </nav>
  );
}
