import React, { useEffect, useState } from 'react';
import { fetchMe, resendOtp } from './api.js';
import AuthScreen from './components/AuthScreen.jsx';
import OtpScreen from './components/OtpScreen.jsx';

const TOKEN_STORAGE_KEY = 'krikbuzz_token';

export default function App() {
  const [token, setToken] = useState(null);
  const [user, setUser] = useState(null);
  const [otpState, setOtpState] = useState(null);
  const [booting, setBooting] = useState(true);

  useEffect(() => {
    let active = true;

    async function restoreSession() {
      const savedToken = window.localStorage.getItem(TOKEN_STORAGE_KEY);
      if (!savedToken) {
        if (active) setBooting(false);
        return;
      }

      try {
        const result = await fetchMe(savedToken);
        if (!active) return;

        if (result.user?.email_verified) {
          setToken(savedToken);
          setUser(result.user);
        } else {
          window.localStorage.removeItem(TOKEN_STORAGE_KEY);
          let initialError = '';
          let resendAfter = 60;
          try {
            const otpResp = await resendOtp(result.user.email, savedToken);
            resendAfter = otpResp.resend_after ?? 60;
          } catch (err) {
            initialError = err.message;
            resendAfter = 0;
          }
          setOtpState({
            email: result.user.email,
            pendingToken: savedToken,
            resendAfter,
            notice: 'Please verify your email to continue.',
            initialError,
          });
        }
      } catch {
        window.localStorage.removeItem(TOKEN_STORAGE_KEY);
      } finally {
        if (active) setBooting(false);
      }
    }

    restoreSession();
    return () => {
      active = false;
    };
  }, []);

  function handleAuthenticated(newToken, newUser) {
    if (!newUser?.email_verified) {
      return;
    }
    window.localStorage.setItem(TOKEN_STORAGE_KEY, newToken);
    setOtpState(null);
    setToken(newToken);
    setUser(newUser);
  }

  function handleSignOut() {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
    setOtpState(null);
  }

  if (booting) {
    return (
      <main className="min-vh-100 d-flex align-items-center justify-content-center p-3">
        <div className="text-center">
          <div className="spinner-border text-success mb-2" role="status" />
          <div className="small text-secondary">Loading Krikbuzz Live...</div>
        </div>
      </main>
    );
  }

  // Gate every app page behind a valid token AND verified email.
  if (!token || !user || !user.email_verified) {
    return (
      <main className="min-vh-100 d-flex align-items-center justify-content-center p-3">
        {otpState ? (
          <OtpScreen
            email={otpState.email}
            pendingToken={otpState.pendingToken}
            initialResendAfter={otpState.resendAfter}
            notice={otpState.notice}
            initialError={otpState.initialError}
            onVerified={handleAuthenticated}
            onBack={() => setOtpState(null)}
          />
        ) : (
          <AuthScreen
            onAuthenticated={handleAuthenticated}
            onRequireOtp={setOtpState}
          />
        )}
      </main>
    );
  }

  return (
    <div className="min-vh-100 d-flex flex-column">
      <header className="kb-brand-bar py-3 px-3 shadow-sm">
        <div className="container d-flex justify-content-between align-items-center gap-2">
          <div className="d-flex align-items-center gap-2">
            <span className="kb-brand-dot" aria-hidden="true" />
            <span className="fw-bold fs-5">Krikbuzz Live</span>
          </div>
          <div className="d-flex align-items-center gap-2">
            <span className="badge text-bg-warning text-uppercase">{user.role}</span>
            <button
              type="button"
              className="btn btn-outline-light btn-sm"
              onClick={handleSignOut}
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="container py-4 flex-grow-1">
        <div className="card kb-home-card bg-white p-4">
          <h1 className="h4 fw-bold mb-2">Welcome, {user.name}</h1>
          <p className="text-secondary mb-3">
            Your email <strong>{user.email}</strong> is verified and your account is ready.
          </p>
          <div className="alert alert-success mb-0" role="status">
            Authentication &amp; OTP verification are live. The live scoreboard and ball feed
            will be added in Phase 2.
          </div>
        </div>
      </main>
    </div>
  );
}
