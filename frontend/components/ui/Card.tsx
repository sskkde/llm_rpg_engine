'use client';

import React from 'react';

interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: 'default' | 'outlined' | 'elevated';
  padding?: 'none' | 'sm' | 'md' | 'lg';
}

export function Card({
  children,
  variant = 'default',
  padding = 'md',
  className = '',
  ...props
}: CardProps) {
  const variants = {
    default: 'bg-surface border border-line shadow-[var(--shadow-card)]',
    outlined: 'bg-transparent border border-line-strong',
    elevated: 'bg-scroll border border-line-strong scroll-frame',
  };

  const paddings = {
    none: '',
    sm: 'p-3',
    md: 'p-5',
    lg: 'p-8',
  };

  return (
    <div
      className={`rounded-2xl ${variants[variant]} ${paddings[padding]} ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}

interface CardHeaderProps extends React.HTMLAttributes<HTMLDivElement> {
  title?: string;
  subtitle?: string;
  action?: React.ReactNode;
}

export function CardHeader({ title, subtitle, action, className = '', children, ...props }: CardHeaderProps) {
  return (
    <div className={`flex items-start justify-between mb-4 ${className}`} {...props}>
      <div className="flex-1">
        {title && (
          <h3 className="text-lg font-display font-semibold text-ink">{title}</h3>
        )}
        {subtitle && (
          <p className="text-sm text-ink-secondary mt-1">{subtitle}</p>
        )}
        {children}
      </div>
      {action && <div className="ml-4">{action}</div>}
    </div>
  );
}

export function CardContent({ children, className = '', ...props }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={`text-ink-secondary ${className}`} {...props}>
      {children}
    </div>
  );
}

interface CardFooterProps {
  children: React.ReactNode;
  align?: 'left' | 'center' | 'right';
  className?: string;
}

export function CardFooter({ children, align = 'right', className = '', ...props }: CardFooterProps) {
  const alignments = {
    left: 'justify-start',
    center: 'justify-center',
    right: 'justify-end',
  };

  return (
    <div className={`flex items-center gap-3 mt-4 pt-4 border-t border-line ${alignments[align]} ${className}`} {...props}>
      {children}
    </div>
  );
}
