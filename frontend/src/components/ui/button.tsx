import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const styles = cva("inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2b3bff] disabled:pointer-events-none disabled:opacity-50", {
  variants: { variant: { primary: "bg-[#06132e] text-white hover:bg-[#2b3bff]", secondary: "border border-[#d9e2ea] bg-white text-[#06132e] hover:border-[#2b3bff]", accent: "bg-[#2b3bff] text-white hover:bg-[#1727e8]", ghost: "bg-transparent text-[#4c5a70] hover:bg-[#ddebf6]" } },
  defaultVariants: { variant: "primary" },
});
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof styles> {}
export function Button({ className, variant, ...props }: ButtonProps) { return <button className={cn(styles({ variant }), className)} {...props} />; }
