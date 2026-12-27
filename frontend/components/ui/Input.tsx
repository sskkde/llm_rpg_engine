'use client';

import React, { forwardRef, useId } from 'react';

interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: string;
  helperText?: string;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ id, label, error, helperText, className = '', ...props }, ref) => {
    const generatedId = useId();
    const inputId = id ?? generatedId;
    return (
      <div className="w-full">
        {label && (
          <label htmlFor={inputId} className="block text-sm font-medium text-ink-secondary mb-1.5">
            {label}
          </label>
        )}
        <input
          id={inputId}
          ref={ref}
          className={`
            w-full px-3.5 py-2.5
            bg-subtle/60
            border rounded-lg
            text-ink
            placeholder:text-ink-muted
            focus:outline-none focus:ring-2 focus:ring-gold/50 focus:border-gold/60
            transition-colors duration-200
            ${error
              ? 'border-cinnabar focus:ring-cinnabar/50'
              : 'border-line hover:border-line-strong'
            }
            disabled:opacity-60 disabled:cursor-not-allowed
            ${className}
          `}
          {...props}
        />
        {error && (
          <p className="mt-1.5 text-sm text-cinnabar">{error}</p>
        )}
        {helperText && !error && (
          <p className="mt-1.5 text-xs text-ink-muted">{helperText}</p>
        )}
      </div>
    );
  }
);

Input.displayName = 'Input';
