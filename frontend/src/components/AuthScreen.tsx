"use client";

import { useEffect, useState } from "react";
import {
  ArrowRight,
  Bot,
  Check,
  FileText,
  GitCommit,
  Loader2,
  Radio,
  Shield,
} from "lucide-react";
import { api } from "@/lib/api";
import { BrandMark } from "@/components/ui/brand-mark";
import { cn } from "@/lib/utils";
import type { AuthSession, InviteLookup } from "@/lib/types";
import { Button } from "@/components/ui/button";

type AuthMode = "login" | "register" | "invite" | "forgot" | "reset";
type TemplateKey =
  | "product_launch"
  | "engineering_rfc"
  | "incident_response"
  | "blank";

const TEMPLATES: { id: TemplateKey; label: string; desc: string }[] = [
  { id: "product_launch", label: "Product launch", desc: "Plan and launch checklist" },
  { id: "engineering_rfc", label: "Engineering RFC", desc: "Design doc and benchmarks" },
  { id: "incident_response", label: "Incident runbook", desc: "Root cause and follow-ups" },
  { id: "blank", label: "Blank", desc: "Start from scratch" },
];

export function AuthScreen({
  inviteToken,
  resetToken,
  onAuthenticated,
}: {
  inviteToken: string | null;
  resetToken: string | null;
  onAuthenticated: (session: AuthSession) => void;
}) {
  const [mode, setMode] = useState<AuthMode>(
    resetToken ? "reset" : inviteToken ? "invite" : "login"
  );
  const [resetRequested, setResetRequested] = useState(false);
  const [inviteInfo, setInviteInfo] = useState<InviteLookup | null>(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [template, setTemplate] = useState<TemplateKey>("product_launch");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sampleEnabled, setSampleEnabled] = useState(false);
  const [registrationEnabled, setRegistrationEnabled] = useState(true);
  const [minPasswordLength, setMinPasswordLength] = useState(12);

  useEffect(() => {
    api
      .authConfig()
      .then((cfg) => {
        setSampleEnabled(cfg.sample_workspace_enabled);
        setRegistrationEnabled(cfg.registration_enabled);
        if (cfg.min_password_length) setMinPasswordLength(cfg.min_password_length);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!inviteToken) return;
    setMode("invite");
    api
      .lookupInvite(inviteToken)
      .then((info) => {
        if (info.email) setEmail(info.email);
        if (!info.valid) {
          setMode("login");
          setError("This invite was already used or has expired. Sign in, or ask for a new invite.");
          return;
        }
        setInviteInfo(info);
      })
      .catch(() => {
        setMode("login");
        setError("This invite link is not valid. Ask for a new one.");
      });
  }, [inviteToken]);

  const finishAuth = (session: AuthSession) => {
    onAuthenticated(session);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (mode === "login") {
        const res = await api.authLogin({ email, password });
        finishAuth(res);
      } else if (mode === "register") {
        const res = await api.authRegister({
          workspace_name: workspaceName,
          name,
          email,
          password,
          template,
        });
        finishAuth(res);
      } else if (mode === "forgot") {
        await api.forgotPassword(email);
        setResetRequested(true);
      } else if (mode === "reset" && resetToken) {
        finishAuth(await api.resetPassword({ token: resetToken, new_password: password }));
      } else if (mode === "invite" && inviteToken) {
        const res = await api.acceptInvite({
          token: inviteToken,
          name,
          email,
          password,
        });
        finishAuth(res);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  };

  const handleSampleWorkspace = async () => {
    setError(null);
    setBusy(true);
    try {
      const res = await api.authSampleSession();
      finishAuth(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open sample workspace");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen w-full grid grid-cols-1 lg:grid-cols-12 bg-surface-0 text-zinc-900 dark:text-zinc-100">
      {/* Left: product context */}
      <div className="hidden lg:flex lg:col-span-6 xl:col-span-7 relative flex-col justify-between overflow-hidden bg-brand-950 p-12 text-brand-50">
        <div className="flex items-center gap-2.5">
          <BrandMark className="bg-brand-50 text-brand-950" />
          <span className="text-[15px] font-semibold tracking-tight">DecisionContext</span>
        </div>

        <div className="max-w-[34rem] space-y-10">
          <div className="space-y-4">
            <h2 className="text-[2.5rem] xl:text-[2.85rem] font-semibold tracking-[-0.025em] leading-[1.08] text-white">
              Your team and its agents, working from the same page.
            </h2>
            <p className="text-[15px] leading-relaxed text-brand-100/75 max-w-md">
              Documents, tasks, conversations and email live together in one project, with a record of who changed what and why.
            </p>
          </div>

          <figure className="rounded-lg bg-white text-zinc-900 shadow-[0_1px_0_rgba(255,255,255,0.1),0_30px_60px_-20px_rgba(0,0,0,0.5)] overflow-hidden">
            <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3">
              <div className="flex items-center gap-2 text-[13px] font-medium">
                <FileText className="h-4 w-4 text-brand-600" />
                Realtime Inference Engine v2
              </div>
              <span className="text-[12px] text-zinc-500">Spec, version 4</span>
            </div>
            <div className="px-4 py-3.5 space-y-1.5 font-mono text-[12px] leading-relaxed">
              <div className="rounded bg-rose-50 px-2 py-0.5 text-rose-800 line-through decoration-rose-300">
                Streaming time to first token under 120 ms (p99)
              </div>
              <div className="rounded bg-emerald-50 px-2 py-0.5 text-emerald-800">
                Streaming time to first token under 75 ms (p99), HTTP/3 fallback
              </div>
            </div>
            <figcaption className="flex items-center justify-between gap-3 border-t border-zinc-200 bg-zinc-50 px-4 py-2.5 text-[12px] text-zinc-600">
              <span className="inline-flex items-center gap-2">
                <GitCommit className="h-3.5 w-3.5 text-zinc-400" />
                Suggested by AI, approved by Maya Chen
              </span>
              <span className="text-zinc-400">2m ago</span>
            </figcaption>
          </figure>
        </div>

        <p className="flex items-center gap-2 text-[12.5px] text-brand-100/60">
          <Shield className="h-3.5 w-3.5" />
          Access is checked per work item, for people and agents alike.
        </p>
      </div>

      {/* Right Authentication Panel */}
      <div className="lg:col-span-6 xl:col-span-5 flex items-center justify-center px-6 py-12 bg-surface-0 relative">
        <div className="w-full max-w-[410px] space-y-6">
          <div className="space-y-1.5 text-center lg:text-left">
            <BrandMark className="mx-auto lg:mx-0 mb-4 lg:hidden bg-brand-700 text-white" />
            <h1 className="text-2xl font-semibold tracking-tight text-zinc-950 dark:text-white">
              {mode === "invite"
                ? "Join your workspace"
                : mode === "register"
                ? "Create your workspace"
                : mode === "forgot"
                ? "Reset your password"
                : mode === "reset"
                ? "Choose a new password"
                : "Welcome back"}
            </h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400">
              {mode === "register"
                ? "Set up a workspace for your team. You can invite people and connect agents afterwards."
                : mode === "forgot"
                ? "We email you a link to choose a new one."
                : mode === "reset"
                ? "You will be signed out on your other devices."
                : mode === "invite"
                ? "Choose your name and password."
                : "Sign in with your work email."}
            </p>
          </div>

          <div className="rounded-xl border border-zinc-200/90 dark:border-white/[0.08] bg-surface-1 p-6 shadow-xs space-y-5">
            {mode === "forgot" || mode === "reset" || (mode === "login" && !registrationEnabled) ? null : mode !== "invite" ? (
              <div className="grid grid-cols-2 gap-1 rounded-lg bg-zinc-900/[0.05] dark:bg-white/[0.04] p-1">
                <button
                  type="button"
                  onClick={() => {
                    setMode("login");
                    setError(null);
                  }}
                  className={cn(
                    "rounded-lg py-1.5 text-xs font-medium transition-all",
                    mode === "login"
                      ? "bg-white dark:bg-white/[0.09] text-zinc-950 dark:text-white shadow-xs"
                      : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                  )}
                >
                  Sign in
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMode("register");
                    setError(null);
                  }}
                  className={cn(
                    "rounded-lg py-1.5 text-xs font-medium transition-all",
                    mode === "register"
                      ? "bg-white dark:bg-white/[0.09] text-zinc-950 dark:text-white shadow-xs"
                      : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                  )}
                >
                  Create workspace
                </button>
              </div>
            ) : (
              <div className="rounded-lg border border-brand-500/25 bg-brand-500/[0.07] px-3.5 py-2.5 text-xs">
                <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                  Join {inviteInfo?.workspace_name || "Workspace"}
                </div>
                {inviteInfo && (
                  <p className="mt-0.5 text-zinc-500">
                    Invited as <span className="font-mono">{inviteInfo.role}</span> · Clearance L
                    {inviteInfo.clearance_level}
                  </p>
                )}
              </div>
            )}

            {error && (
              <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-3.5 text-xs">
              {mode === "register" && (
                <div>
                  <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                    Workspace Name
                  </label>
                  <input
                    required
                    value={workspaceName}
                    onChange={(e) => setWorkspaceName(e.target.value)}
                    placeholder="Acme Corp"
                    className="h-10 w-full rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-white/[0.03] px-3.5 text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/60 focus:ring-2 focus:ring-brand-500/15 focus:outline-hidden transition-all"
                  />
                </div>
              )}

              {(mode === "register" || mode === "invite") && (
                <div>
                  <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                    Your Full Name
                  </label>
                  <input
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Alex Rivera"
                    className="h-10 w-full rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-white/[0.03] px-3.5 text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/60 focus:ring-2 focus:ring-brand-500/15 focus:outline-hidden transition-all"
                  />
                </div>
              )}

              {mode !== "reset" && <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  Work email
                </label>
                <input
                  required
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@company.com"
                  className="h-10 w-full rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-white/[0.03] px-3.5 text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/60 focus:ring-2 focus:ring-brand-500/15 focus:outline-hidden transition-all"
                />
              </div>}

              {mode !== "forgot" && <div>
                <div className="flex justify-between font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  <label htmlFor="auth-password">{mode === "reset" ? "New password" : "Password"}</label>
                  {mode === "login" && (
                    <button
                      type="button"
                      onClick={() => {
                        setMode("forgot");
                        setError(null);
                      }}
                      className="font-normal text-brand-600 dark:text-brand-400 hover:underline"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <input
                  required
                  id="auth-password"
                  type="password"
                  minLength={mode === "login" ? 1 : minPasswordLength}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={
                    mode === "login"
                      ? "Enter your password"
                      : `Minimum ${minPasswordLength} characters`
                  }
                  className="h-10 w-full rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-white/[0.03] px-3.5 text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/60 focus:ring-2 focus:ring-brand-500/15 focus:outline-hidden transition-all"
                />
              </div>}

              {resetRequested && mode === "forgot" && (
                <p role="status" className="text-zinc-600 dark:text-zinc-300">
                  If that address has an account, a link is on its way. Nothing after a few minutes?
                  This server may not send email: ask a workspace admin for a reset link.
                </p>
              )}

              {mode === "register" && (
                <div>
                  <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                    Starter Template
                  </label>
                  <div className="grid grid-cols-2 gap-1.5">
                    {TEMPLATES.map((tpl) => {
                      const selected = template === tpl.id;
                      return (
                        <button
                          key={tpl.id}
                          type="button"
                          onClick={() => setTemplate(tpl.id)}
                          className={cn(
                            "flex flex-col items-start rounded-lg border p-2.5 text-left transition-all",
                            selected
                              ? "border-brand-500/50 bg-brand-500/10"
                              : "border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/70 dark:bg-white/[0.02] hover:bg-zinc-100/70 dark:hover:bg-white/[0.05]"
                          )}
                        >
                          <span className="flex items-center gap-1 font-medium text-zinc-900 dark:text-zinc-100">
                            {selected && <Check className="h-3 w-3 text-brand-400" />}
                            {tpl.label}
                          </span>
                          <span className="text-[10.5px] text-zinc-500">
                            {tpl.desc}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <Button
                type="submit"
                size="md"
                variant="primary"
                disabled={busy}
                className="w-full h-10 mt-2"
              >
                {busy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <>
                    {mode === "login"
                      ? "Sign in"
                      : mode === "register"
                      ? "Create workspace"
                      : mode === "forgot"
                      ? "Email me a link"
                      : mode === "reset"
                      ? "Save and sign in"
                      : "Join workspace"}
                  </>
                )}
              </Button>
            </form>

            {(mode === "forgot" || mode === "reset") && (
              <button
                type="button"
                onClick={() => {
                  setMode("login");
                  setError(null);
                  setPassword("");
                }}
                className="text-xs text-zinc-500 hover:underline"
              >
                Back to sign in
              </button>
            )}

            {sampleEnabled && (
              <div className="border-t border-zinc-200/70 dark:border-white/[0.07] pt-4 flex items-center justify-between gap-2 text-[11px] text-zinc-500">
                <span>Just looking around?</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleSampleWorkspace}
                  className="font-medium text-brand-500 dark:text-brand-400 hover:underline"
                >
                  Open the sample workspace
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
