import React from "react";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
}

export function Button({
  variant = "secondary",
  size = "md",
  className = "",
  children,
  ...props
}: ButtonProps) {
  const base =
    "inline-flex items-center justify-center gap-2 font-medium transition-colors rounded-[10px] focus:outline-none focus-visible:ring-1 focus-visible:ring-[#D8DDE2] disabled:opacity-45 disabled:pointer-events-none cursor-pointer whitespace-nowrap";

  const variants: Record<NonNullable<ButtonProps["variant"]>, string> = {
    primary: "bg-[#FFFFFF] text-[#080A0C] hover:bg-[#E5E8EB]",
    secondary:
      "bg-[#101316] text-[#F5F5F5] border border-[#252A30] hover:bg-[#15191D] hover:border-[#363D45]",
    ghost: "bg-transparent text-[#B7BDC4] hover:bg-[#15191D] hover:text-[#F5F5F5]",
    danger:
      "bg-[#EF4444]/15 text-[#EF4444] border border-[#EF4444]/35 hover:bg-[#EF4444]/25",
  };

  const sizes: Record<NonNullable<ButtonProps["size"]>, string> = {
    sm: "h-8 px-3 text-xs",
    md: "h-10 px-4 text-[13px]",
    lg: "h-11 px-5 text-sm",
  };

  return (
    <button
      className={`${base} ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
