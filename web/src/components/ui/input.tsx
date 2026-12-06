import * as React from "react";
import { cn } from "@/lib/utils";

export function Input({ className, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      className={cn(
        "flex h-9 w-full min-w-0 rounded-md border border-input bg-well px-3 py-1 text-sm transition-[color,box-shadow] outline-none placeholder:text-faint focus-visible:border-ring focus-visible:bg-card disabled:opacity-50 file:border-0 file:bg-transparent file:text-sm file:font-medium",
        className,
      )}
      {...props}
    />
  );
}

export function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      className={cn(
        "flex min-h-16 w-full rounded-md border border-input bg-well px-3 py-2 text-sm outline-none placeholder:text-faint focus-visible:border-ring focus-visible:bg-card",
        className,
      )}
      {...props}
    />
  );
}
