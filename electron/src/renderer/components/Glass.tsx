import { useEffect, useRef, type ComponentPropsWithoutRef } from 'react';

export type GlassTone = 'light' | 'dark';

type GlassProps<Tag extends 'div' | 'button' | 'input' | 'nav' | 'dialog'> =
  ComponentPropsWithoutRef<Tag> & { tone?: GlassTone };

export function GlassCard({ tone = 'light', className = '', ...props }: GlassProps<'div'>) {
  return <div {...props} data-glass-tone={tone} className={`wm-glass wm-glass-card ${className}`} />;
}

export function GlassButton({ tone = 'light', className = '', type = 'button', ...props }: GlassProps<'button'>) {
  return <button {...props} type={type} data-glass-tone={tone}
    className={`wm-glass wm-glass-button tw:inline-flex tw:items-center tw:justify-center tw:gap-2 ${className}`} />;
}

export function GlassInput({ tone = 'light', className = '', ...props }: GlassProps<'input'>) {
  return <input {...props} data-glass-tone={tone} className={`wm-glass wm-glass-input tw:w-full ${className}`} />;
}

export function GlassNavbar({ tone = 'light', className = '', ...props }: GlassProps<'nav'>) {
  return <nav {...props} data-glass-tone={tone}
    className={`wm-glass wm-glass-navbar tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2 ${className}`} />;
}

export function GlassModal({ tone = 'light', className = '', open, onDismiss, ...props }:
  Omit<GlassProps<'dialog'>, 'onClose' | 'onCancel'> & { onDismiss: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return <dialog {...props} ref={ref} data-glass-tone={tone} className={`wm-glass wm-glass-modal ${className}`}
    onCancel={(event) => { event.preventDefault(); onDismiss(); }} />;
}
