"use client";

import * as React from "react";
import { ArrowUp } from "lucide-react";
import { cn } from "@/lib/utils";

export type BranchingReasoningStatus = "idle" | "branching" | "choosing" | "answering" | "done";
export type ReasoningBranch = { id: string; title: string; note: string; score?: number; chosen?: boolean };
export type BranchingReasoningChatInputProps = {
  value?: string; defaultValue?: string; onValueChange?: (value: string) => void;
  onSubmit?: (value: string) => void; onStop?: () => void; placeholder?: string;
  disabled?: boolean; className?: string; label?: string;
};

/** Composer adapted from the supplied 21st.dev component; Pursuit owns all conversation state and responses. */
export function BranchingReasoningChatInput({ value, defaultValue = "", onValueChange, onSubmit, placeholder = "Write a message…", disabled = false, className, label = "Message Pursuit" }: BranchingReasoningChatInputProps) {
  const [draft, setDraft] = React.useState(defaultValue);
  const text = value ?? draft;
  function change(next: string) { if (value === undefined) setDraft(next); onValueChange?.(next); }
  function submit(event: React.FormEvent) { event.preventDefault(); const clean = text.trim(); if (!clean || disabled || !onSubmit) return; onSubmit(clean); change(""); }
  return <form data-slot="branching-reasoning-chat-input" data-composer onSubmit={submit} className={cn("composer", className)}>
    <label className="sr-only" htmlFor="pursuit-message-input">{label}</label>
    <textarea id="pursuit-message-input" aria-label={label} value={text} placeholder={placeholder} disabled={disabled} rows={1}
      onChange={(event) => change(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
    <button className="send-button" type="submit" aria-label="Send message" disabled={disabled || !text.trim() || !onSubmit}><ArrowUp size={20} aria-hidden="true" /></button>
  </form>;
}
export default BranchingReasoningChatInput;
