import * as React from "react";
import { Check, ChevronDown, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export interface ComboOption {
  value: string;
  hint?: string;
  group?: string;
}

/** A text input with a list of suggestions: pick one or type any value. */
export function Combobox({ value, onChange, options, placeholder, ariaLabel, className, loading, emptyText, testId }: {
  value: string;
  onChange: (v: string) => void;
  options: ComboOption[];
  placeholder?: string;
  ariaLabel: string;
  className?: string;
  loading?: boolean;
  /** shown when typing matches no suggestion (the typed value is still used) */
  emptyText?: string;
  testId?: string;
}) {
  const id = React.useId();
  const listId = `${id}-list`;
  const inputRef = React.useRef<HTMLInputElement>(null);
  const listRef = React.useRef<HTMLUListElement>(null);
  const [open, setOpen] = React.useState(false);
  const [filtering, setFiltering] = React.useState(false); // only after typing: opening shows all
  const [active, setActive] = React.useState(-1);
  const q = value.trim().toLowerCase();
  const shown = filtering && q ? options.filter((o) => `${o.value} ${o.hint ?? ""}`.toLowerCase().includes(q)) : options;

  React.useEffect(() => {
    if (!open || active < 0) return;
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  const show = (filter: boolean) => {
    setFiltering(filter);
    setOpen(true);
    setActive(filter ? -1 : Math.max(0, options.findIndex((o) => o.value === value)));
  };
  const pick = (v: string) => {
    onChange(v);
    setOpen(false);
    inputRef.current?.focus();
  };
  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) return show(false);
      if (!shown.length) return;
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i < 0 ? (step > 0 ? 0 : shown.length - 1) : (i + step + shown.length) % shown.length));
    } else if (e.key === "Enter" && open) {
      e.preventDefault(); // the typed text is kept when no suggestion is highlighted
      if (active >= 0 && shown[active]) pick(shown[active].value);
      else setOpen(false);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      setOpen(false);
    }
  };

  return (
    <div className={cn("relative min-w-0", className)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false); }}>
      <input ref={inputRef} role="combobox" aria-label={ariaLabel} aria-expanded={open} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={open && active >= 0 ? `${id}-${active}` : undefined}
        value={value} placeholder={placeholder} autoComplete="off" spellCheck={false} data-testid={testId}
        onChange={(e) => { onChange(e.target.value); show(true); }}
        onClick={() => !open && show(false)} onKeyDown={onKeyDown}
        className="flex h-8 w-full min-w-0 rounded-md border border-input bg-card py-1 pr-8 pl-2.5 font-mono text-xs transition-[color,box-shadow] outline-none placeholder:font-sans placeholder:text-muted-foreground hover:border-ring/60 focus-visible:border-ring" />
      <button type="button" tabIndex={-1} aria-hidden
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => { if (open) setOpen(false); else { show(false); inputRef.current?.focus(); } }}
        className="absolute inset-y-0 right-0 flex w-8 cursor-pointer items-center justify-center text-muted-foreground hover:text-foreground">
        {loading ? <Loader2 className="size-3.5 animate-spin" /> : <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} />}
      </button>
      {open && (
        <ul ref={listRef} id={listId} role="listbox"
          className="absolute top-full left-0 z-50 mt-1 max-h-72 w-full min-w-64 overflow-auto rounded-lg bg-popover p-1 text-popover-foreground shadow-lift">
          {shown.map((o, i) => (
            <React.Fragment key={o.value}>
              {o.group && o.group !== shown[i - 1]?.group && (
                <li role="presentation" className="px-2 pt-2 pb-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">{o.group}</li>
              )}
              <li id={`${id}-${i}`} data-index={i} role="option" aria-selected={o.value === value}
                onMouseDown={(e) => e.preventDefault()} onClick={() => pick(o.value)} onMouseMove={() => setActive(i)}
                className={cn("relative flex cursor-pointer flex-col rounded-md py-1.5 pr-7 pl-2 select-none", i === active && "bg-accent text-accent-foreground")}>
                <span className="font-mono text-xs break-all">{o.value}</span>
                {o.hint && <span className="text-[11px] text-muted-foreground">{o.hint}</span>}
                {o.value === value && <Check className="absolute top-2 right-2 size-3.5" />}
              </li>
            </React.Fragment>
          ))}
          {loading && !shown.length && <li role="presentation" className="flex items-center gap-2 px-2 py-1.5 text-xs text-muted-foreground"><Loader2 className="size-3.5 animate-spin" /></li>}
          {!loading && !shown.length && emptyText && <li role="presentation" className="px-2 py-1.5 text-xs text-muted-foreground">{emptyText}</li>}
        </ul>
      )}
    </div>
  );
}
