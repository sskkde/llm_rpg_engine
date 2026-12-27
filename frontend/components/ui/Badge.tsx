'use client';

import React from 'react';

interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: 'default' | 'success' | 'warning' | 'error' | 'info' | 'neutral';
  size?: 'sm' | 'md';
}

export function Badge({
  children,
  variant = 'default',
  size = 'sm',
  className = '',
  ...props
}: BadgeProps) {
  const variants = {
    default: 'bg-gold/15 text-gold border border-gold/25',
    success: 'bg-jade/15 text-jade border border-jade/25',
    warning: 'bg-gold/20 text-gold border border-gold/35',
    error: 'bg-cinnabar/15 text-cinnabar border border-cinnabar/30',
    info: 'bg-mineral/15 text-mineral border border-mineral/25',
    neutral: 'bg-subtle text-ink-secondary border border-line',
  };

  const sizes = {
    sm: 'px-2 py-0.5 text-xs',
    md: 'px-2.5 py-1 text-xs sm:text-sm',
  };

  return (
    <span
      className={`inline-flex items-center font-medium rounded-full ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    >
      {children}
    </span>
  );
}
