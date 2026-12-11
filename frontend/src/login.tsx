import React, {useEffect, useRef, useState} from 'react';
import {
  AlertCircle,
  ArrowRight,
  ChevronRight,
  ClipboardCheck,
  Eye,
  EyeOff,
  FilePlus2,
  LockKeyhole,
  Shield,
  ShieldCheck,
  UserCheck,
  Wrench,
} from 'lucide-react';
import {getSession, post, setCsrf, api, ApiError, type User} from './api';
import {authClient, authConfig, clearProviderSession, type AuthConfig} from './auth';
import {db, readMeta} from './offline';

const OTP_LENGTH = 8;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function GoogleIcon() {
  return (
    <svg className="google-icon" aria-hidden="true" viewBox="0 0 48 48" width="20" height="20">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5Z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.17 7.09-10.35 7.09-17.65Z" />
      <path fill="#FBBC05" d="M10.53 28.59A14.4 14.4 0 0 1 9.75 24c0-1.59.27-3.13.76-4.59l-7.98-6.19A23.9 23.9 0 0 0 0 24c0 3.87.93 7.53 2.56 10.78l7.97-6.19Z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.91-5.8l-7.73-6c-2.15 1.45-4.92 2.3-8.18 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48Z" />
    </svg>
  );
}

type FieldErrors = Partial<Record<'identifier' | 'password' | 'email' | 'code', string>>;

export function Login({
  onLogin,
  links,
  currentUser,
  onContinue,
}: {
  onLogin: (u: User) => Promise<void>;
  links: React.ReactNode;
  currentUser?: User | null;
  onContinue?: () => void;
}) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState<'google' | 'send' | 'verify' | 'local' | null>(null);
  const [error, setError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [status, setStatus] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [sentEmail, setSentEmail] = useState('');
  const [code, setCode] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [resendAt, setResendAt] = useState(0);
  const [now, setNow] = useState(Date.now());

  const identifierInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  const emailInput = useRef<HTMLInputElement>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);

  const otpReady = config?.email_otp_enabled !== false;
  const verifying = Boolean(sentEmail);
  const remaining = Math.max(0, Math.ceil((resendAt - now) / 1000));

  useEffect(() => () => { mounted.current = false; }, []);
  useEffect(() => {
    let active = true;
    setError('');
    authConfig()
      .then((value) => { if (active) setConfig(value); })
      .catch((e) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [attempt]);
  useEffect(() => { if (verifying) codeInput.current?.focus(); }, [verifying]);
  useEffect(() => {
    if (!resendAt) return;
    const timer = setInterval(() => {
      const value = Date.now();
      setNow(value);
      if (value >= resendAt) clearInterval(timer);
    }, 1000);
    return () => clearInterval(timer);
  }, [resendAt]);

  async function checkAuthor(identifier?: string) {
    const old = await readMeta('actor');
    const count = await db.outbox.count();
    if (count && (!old || (await db.outbox.filter((op) => op.owner !== old.id).count()))) {
      throw new Error('This device has unsent evidence. Restore the original author before signing in.');
    }
    if (config?.mode === 'local' && old && count && identifier && identifier.trim().toLowerCase() !== old.identifier.toLowerCase()) {
      throw new Error('This device has unsent evidence. Sign in as its original author before switching accounts.');
    }
  }

  async function google() {
    setBusy('google');
    setError('');
    setFieldErrors({});
    setStatus('');
    try {
      await checkAuthor();
      const client = await authClient();
      if (!client) throw new Error('Google sign-in is not configured.');
      const {error: oauthError} = await client.auth.signInWithOAuth({
        provider: 'google',
        options: {redirectTo: location.origin + '/auth/callback', queryParams: {prompt: 'select_account'}},
      });
      if (oauthError) throw new Error('Google sign-in could not start. Reconnect and retry.');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function sendCode() {
    if (busy || remaining > 0 || !otpReady) return;
    const destination = (sentEmail || email).trim().toLowerCase();
    if (!sentEmail && !EMAIL_RE.test(destination)) {
      const msg = destination
        ? 'Enter a valid invited email address (for example, name@example.org).'
        : 'Enter your invited email address to receive a sign-in code.';
      setFieldErrors({email: msg});
      setError(msg);
      emailInput.current?.focus();
      return;
    }
    setBusy('send');
    setError('');
    setFieldErrors({});
    setStatus('');
    try {
      await checkAuthor(destination);
      const client = await authClient();
      if (!client) throw new Error('Email sign-in is not configured.');
      const {error: otpError} = await client.auth.signInWithOtp({
        email: destination,
        options: {shouldCreateUser: false},
      });
      if (otpError && otpError.status !== 400 && otpError.status !== 422) {
        throw new Error(
          otpError.status === 429
            ? 'Too many code requests. Wait a minute before trying again.'
            : 'Could not request a code. Reconnect and try again.',
        );
      }
      // Do not disclose whether an address has an invited account.
      setSentEmail(destination);
      setCode('');
      setStatus('If this email has an invited account, a code will arrive shortly. Check your inbox and spam folder.');
      const value = Date.now();
      setNow(value);
      setResendAt(value + 60000);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function verifyCode() {
    if (busy) return;
    if (!new RegExp(`^\\d{${OTP_LENGTH}}$`).test(code)) {
      const msg = `Enter the ${OTP_LENGTH}-digit verification code sent to your email.`;
      setFieldErrors({code: msg});
      setError(msg);
      codeInput.current?.focus();
      return;
    }
    setBusy('verify');
    setError('');
    setFieldErrors({});
    setStatus('');
    let verified = false;
    try {
      await checkAuthor(sentEmail);
      const client = await authClient();
      if (!client) throw new Error('Email sign-in is not configured.');
      const {data, error: verifyError} = await client.auth.verifyOtp({
        email: sentEmail,
        token: code,
        type: 'email',
      });
      if (verifyError || !data.session) {
        throw new Error('The code is invalid or expired. Try again or request a new code.');
      }
      verified = true;
      if (!mounted.current) {
        await clearProviderSession().catch(() => {});
        return;
      }
      setCode('');
      let sessionUser;
      try{sessionUser=await getSession()}catch(error){
        if(error instanceof ApiError&&error.status===403){let pending=false;try{await api('/invitations/preview');pending=true}catch{}if(pending){location.assign('/auth/callback?type=invite');return;}}
        throw error;
      }
      if (!mounted.current) {
        await clearProviderSession().catch(() => {});
        return;
      }
      await onLogin(sessionUser);
    } catch (e) {
      const msg = (e as Error).message;
      if (mounted.current) {
        setError(msg);
        if (msg.toLowerCase().includes('code')) setFieldErrors({code: msg});
      }
      if (mounted.current || verified) await clearProviderSession().catch(() => {});
      if (mounted.current) codeInput.current?.focus();
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (config?.mode === 'supabase') {
      if (verifying) await verifyCode();
      else await sendCode();
      return;
    }
    if (config?.mode !== 'local') return;
    const identifier = (identifierInput.current?.value ?? email).trim();
    const enteredPassword = passwordInput.current?.value ?? password;
    const nextErrors: FieldErrors = {};
    if (!identifier || !EMAIL_RE.test(identifier)) {
      nextErrors.identifier = identifier
        ? 'Enter a valid account email (for example, reporter@shield.demo).'
        : 'Enter your invited account identifier.';
    }
    if (!enteredPassword) {
      nextErrors.password = 'Enter your password to sign in.';
    }
    if (nextErrors.identifier || nextErrors.password) {
      setFieldErrors(nextErrors);
      setError(nextErrors.identifier || nextErrors.password || 'Check the highlighted fields.');
      if (nextErrors.identifier) identifierInput.current?.focus();
      else passwordInput.current?.focus();
      return;
    }
    setBusy('local');
    setError('');
    setFieldErrors({});
    try {
      await checkAuthor(identifier);
      const r = await post('/session/login', {identifier, password:enteredPassword});
      setCsrf(r.data.csrf_token);
      setPassword('');
      await onLogin(await getSession());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  function changeEmail() {
    setSentEmail('');
    setCode('');
    setError('');
    setFieldErrors({});
    setStatus('');
  }

  return (
    <section className="login-wrap">
      <div className="login-story">
        <div className="login-emblem" aria-hidden="true">
          <Shield size={36} />
        </div>
        <h1>
          Evidence in the field.
          <br />
          Accountability in the response.
        </h1>
        <p>
          Capture suspected dust observations, keep them safely through a lost connection, and
          follow verified human review and mitigation.
        </p>
        <div className="story-step" aria-label="How SHIELD works">
          <span>Capture safely</span>
          <ChevronRight aria-hidden="true" />
          <span>Human review</span>
          <ChevronRight aria-hidden="true" />
          <span>Recorded response</span>
        </div>

        <div className="role-overview" aria-label="SHIELD workspaces by team role">
          <div className="role-card">
            <FilePlus2 size={18} aria-hidden="true" />
            <div>
              <strong>Reporter &amp; Facilitator</strong>
              <span>Record dust safely offline and track private receipts.</span>
            </div>
          </div>
          <div className="role-card">
            <ClipboardCheck size={18} aria-hidden="true" />
            <div>
              <strong>Field Inspector</strong>
              <span>Cache assigned visits and log time-bound findings.</span>
            </div>
          </div>
          <div className="role-card">
            <Wrench size={18} aria-hidden="true" />
            <div>
              <strong>Mitigation Contractor</strong>
              <span>Submit approved action proof for independent review.</span>
            </div>
          </div>
          <div className="role-card">
            <UserCheck size={18} aria-hidden="true" />
            <div>
              <strong>Site Reviewer</strong>
              <span>Verify evidence, assign owners, and close cases independently.</span>
            </div>
          </div>
        </div>
        <small className="login-privacy-foot">
          Private, invited-only access for field and review teams. Role and site scope are assigned by your coordinator.
        </small>
      </div>

      <form className="panel login-form" onSubmit={submit} noValidate aria-busy={Boolean(busy)}>
        <span className="login-security">
          <LockKeyhole size={15} aria-hidden="true" />
          Invited team access
        </span>
        <h2>{verifying ? 'Check your email' : 'Sign in to SHIELD'}</h2>
        <p>
          {verifying ? (
            <>
              Enter the {OTP_LENGTH}-digit sign-in code for <strong>{sentEmail}</strong>.
            </>
          ) : (
            'Sign in with your invited account to open your assigned workspace.'
          )}
        </p>

        {currentUser && onContinue && (
          <div className="notice session-resume" role="status">
            <ShieldCheck size={18} aria-hidden="true" />
            <div className="session-resume-body">
              <span>
                Signed in as <strong>{currentUser.display_name}</strong>.
              </span>
              <button type="button" className="button" onClick={onContinue}>
                Return to my workspace <ArrowRight size={16} aria-hidden="true" />
              </button>
            </div>
          </div>
        )}

        {error && (
          <div className="notice error" role="alert">
            <AlertCircle size={18} aria-hidden="true" />
            <div>{error}</div>
          </div>
        )}
        {status && (
          <p className="auth-status" role="status">
            {status}
          </p>
        )}

        {config?.mode === 'supabase' && (
          <>
            <button
              type="button"
              className="button google-sign-in"
              disabled={Boolean(busy) || !config.google_enabled}
              onClick={() => void google()}
            >
              <GoogleIcon />
              {busy === 'google' ? 'Opening Google…' : 'Sign in with Google'}
            </button>
            {!config.google_enabled && (
              <p className="small">
                Google sign-in is being configured.
                {config.email_enabled ? ' You can use an email code below.' : ''}
              </p>
            )}
            {config.email_enabled && (
              <>
                <p className="auth-divider">or continue with email</p>
                {verifying ? (
                  <>
                    <label htmlFor="otp-code">
                      Verification code
                      <input
                        id="otp-code"
                        ref={codeInput}
                        className="otp-input"
                        name="code"
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        pattern={`[0-9]{${OTP_LENGTH}}`}
                        maxLength={OTP_LENGTH}
                        required
                        value={code}
                        onChange={(e) => {
                          setCode(e.target.value.replace(/\D/g, '').slice(0, OTP_LENGTH));
                          if (fieldErrors.code) setFieldErrors((prev) => ({...prev, code: undefined}));
                        }}
                        aria-invalid={Boolean(fieldErrors.code) || undefined}
                        aria-describedby={fieldErrors.code ? 'otp-code-error otp-help' : 'otp-help'}
                        disabled={Boolean(busy)}
                      />
                    </label>
                    {fieldErrors.code && (
                      <p className="field-error" id="otp-code-error">
                        <AlertCircle size={15} aria-hidden="true" />
                        <span>{fieldErrors.code}</span>
                      </p>
                    )}
                    <p className="small auth-helper" id="otp-help">
                      Use the latest 8-digit code. Never share it with anyone.
                    </p>
                    <button
                      type="submit"
                      className="button primary"
                      disabled={Boolean(busy) || code.length !== OTP_LENGTH}
                    >
                      {busy === 'verify' ? 'Verifying…' : 'Verify and sign in'}
                    </button>
                    <div className="otp-actions">
                      <button
                        type="button"
                        className="button"
                        disabled={Boolean(busy) || remaining > 0}
                        onClick={() => void sendCode()}
                      >
                        {busy === 'send'
                          ? 'Sending code…'
                          : remaining > 0
                            ? `Resend code in ${remaining}s`
                            : 'Resend code'}
                      </button>
                      <button type="button" className="button" disabled={Boolean(busy)} onClick={changeEmail}>
                        Change email
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <label htmlFor="auth-email">
                      Email address
                      <input
                        id="auth-email"
                        ref={emailInput}
                        name="email"
                        type="email"
                        autoComplete="email"
                        required
                        value={email}
                        onChange={(e) => {
                          setEmail(e.target.value);
                          if (fieldErrors.email) setFieldErrors((prev) => ({...prev, email: undefined}));
                        }}
                        placeholder="you@example.com"
                        aria-invalid={Boolean(fieldErrors.email) || undefined}
                        aria-describedby={fieldErrors.email ? 'auth-email-error' : undefined}
                        disabled={Boolean(busy)}
                      />
                    </label>
                    {fieldErrors.email && (
                      <p className="field-error" id="auth-email-error">
                        <AlertCircle size={15} aria-hidden="true" />
                        <span>{fieldErrors.email}</span>
                      </p>
                    )}
                    <button
                      type="submit"
                      className="button primary"
                      disabled={Boolean(busy) || remaining > 0 || !otpReady}
                    >
                      {busy === 'send'
                        ? 'Sending code…'
                        : remaining > 0
                          ? `Send code in ${remaining}s`
                          : 'Send sign-in code'}
                    </button>
                    {!otpReady && (
                      <p className="small auth-helper">
                        Email codes are not available yet. Contact your coordinator.
                      </p>
                    )}
                  </>
                )}
              </>
            )}
          </>
        )}

        {config?.mode === 'local' && (
          <>
            <label htmlFor="local-identifier">
              Identifier
              <input
                id="local-identifier"
                ref={identifierInput}
                name="identifier"
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (fieldErrors.identifier) setFieldErrors((prev) => ({...prev, identifier: undefined}));
                }}
                placeholder="you@shield.demo"
                aria-invalid={Boolean(fieldErrors.identifier) || undefined}
                aria-describedby={fieldErrors.identifier ? 'local-identifier-error' : undefined}
                disabled={Boolean(busy)}
              />
              {fieldErrors.identifier && (
                <span className="field-error" id="local-identifier-error">
                  <AlertCircle size={15} aria-hidden="true" />
                  <span>{fieldErrors.identifier}</span>
                </span>
              )}
            </label>

            <div className="field-group">
              <label htmlFor="local-password">Password</label>
              <div className="password-field">
                <input
                  id="local-password"
                  ref={passwordInput}
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (fieldErrors.password) setFieldErrors((prev) => ({...prev, password: undefined}));
                  }}
                  aria-invalid={Boolean(fieldErrors.password) || undefined}
                  aria-describedby={fieldErrors.password ? 'local-password-error' : undefined}
                  disabled={Boolean(busy)}
                />
                <button
                  type="button"
                  className="password-toggle"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showPassword}
                >
                  {showPassword ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
                </button>
              </div>
              {fieldErrors.password && (
                <span className="field-error" id="local-password-error">
                  <AlertCircle size={15} aria-hidden="true" />
                  <span>{fieldErrors.password}</span>
                </span>
              )}
            </div>

            <button type="submit" className="button primary" disabled={Boolean(busy)}>
              {busy === 'local' ? 'Signing in…' : 'Sign in'}
            </button>
          </>
        )}

        {!config && !error && <p role="status">Loading sign-in options…</p>}
        {!config && error && (
          <button type="button" className="button" onClick={() => setAttempt((value) => value + 1)}>
            Retry sign-in options
          </button>
        )}

        <details className="onboarding-guide">
          <summary>New or invited user? How access works</summary>
          <div className="onboarding-body">
            <p className="small">
              SHIELD uses <strong>invited-only, site-scoped accounts</strong>—there is no public self-registration, keeping community reports and staff assignments private.
            </p>
            <ul className="small">
              <li>
                <strong>Invited onboarding:</strong> Your site coordinator invites your email or Google account and binds your role (Reporter, Inspector, Contractor, or Reviewer) before first sign-in.
              </li>
              <li>
                <strong>Unassigned accounts:</strong> Signing in before a site role is assigned shows an <em>Access not configured</em> notice until your coordinator activates your membership.
              </li>
              <li>
                <strong>Field connectivity:</strong> First sign-in needs connectivity to prepare offline storage; once prepared, drafts stay safe on this device.
              </li>
            </ul>
          </div>
        </details>

        <p className="small login-note">
          Your coordinator assigns your role and site access. First sign-in needs connectivity; saved observations stay on this device.
        </p>
        <div className="form-links">{links}</div>
      </form>
    </section>
  );
}
