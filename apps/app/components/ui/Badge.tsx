/**
 * Badge Component
 * Status indicators and labels
 */

import { ReactNode } from "react";

interface BadgeProps {
  children: ReactNode;
  variant?: "default" | "success" | "warning" | "danger" | "info" | "brand";
  size?: "sm" | "md" | "lg";
  className?: string;
}

export function Badge({
  children,
  variant = "default",
  size = "md",
  className = "",
}: BadgeProps) {
  // Mixed with the text colour, so they stay readable on the light and the dark theme
  const variantStyles = {
    default: "bg-gray-100 text-gray-700",
    success: "bg-success-500/15 text-[color-mix(in_srgb,var(--success-500)_45%,var(--foreground))]",
    warning: "bg-warning-500/15 text-[color-mix(in_srgb,var(--warning-500)_45%,var(--foreground))]",
    danger: "bg-danger-500/15 text-[color-mix(in_srgb,var(--danger-500)_45%,var(--foreground))]",
    info: "bg-info-500/15 text-[color-mix(in_srgb,var(--info-500)_45%,var(--foreground))]",
    brand: "bg-brand-500/15 text-[color-mix(in_srgb,var(--brand-500)_45%,var(--foreground))]",
  };

  const sizeStyles = {
    sm: "px-2 py-0.5 text-xs",
    md: "px-2.5 py-1 text-sm",
    lg: "px-3 py-1.5 text-base",
  };

  return (
    <span
      className={`
        inline-flex items-center gap-1
        font-medium rounded-full
        ${variantStyles[variant]}
        ${sizeStyles[size]}
        ${className}
      `}
    >
      {children}
    </span>
  );
}

export function DotBadge({
  variant = "default",
  className = "",
}: {
  variant?: "default" | "success" | "warning" | "danger" | "info";
  className?: string;
}) {
  const colors = {
    default: "bg-gray-400",
    success: "bg-success-500",
    warning: "bg-warning-500",
    danger: "bg-danger-500",
    info: "bg-info-500",
  };

  return (
    <span className={`w-2 h-2 rounded-full ${colors[variant]} ${className}`} />
  );
}
