import React, { useEffect, useState } from 'react';
import { fetchMe, resendOtp } from './api.js';
import AuthScreen from './components/AuthScreen.jsx';
import MatchCentre from './components/MatchCentre.jsx';
import OtpScreen from './components/OtpScreen.jsx';
import RealMatches from './components/RealMatches.jsx';
import StadiumBackdrop from './components/StadiumBackdrop.jsx';

const TOKEN_STORAGE_KEY = 'krikbuzz_token';

export default function App() {
  const [token, setToken] = useState(null);
  const [user, setUser] = useState(null);
  const [otpState, setOtpState] = useState(null);
  const [booting, setBooting] = useState(true);
  const [feedMode, setFeedMode] = useState('demo'); // 'demo' | 'real'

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
      <>
        <StadiumBackdrop />
        <main className="kb-foreground min-vh-100 d-flex align-items-center justify-content-center p-3">
          <div className="text-center">
            <div className="spinner-border text-success mb-2" role="status" />
            <div className="small text-secondary">Loading Krikbuzz Live...</div>
          </div>
        </main>
      </>
    );
  }

  // Gate every app page behind a valid token AND verified email.
  if (!token || !user || !user.email_verified) {
    return (
      <>
        <StadiumBackdrop />
        <main className="kb-foreground min-vh-100 d-flex align-items-center justify-content-center p-3">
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
      </>
    );
  }

  return (
    <>
      <StadiumBackdrop />
      <div className="kb-foreground min-vh-100 d-flex flex-column">
        <header className="kb-brand-bar py-3 px-3">
          <div className="container d-flex justify-content-between align-items-center gap-2">
            <div className="d-flex align-items-center gap-2">
              <span className="kb-cricket-ball" aria-hidden="true" />
              <span className="kb-brand-title fs-5">Krikbuzz Live</span>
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

        <main className="container py-3 py-sm-4 flex-grow-1">
          <div
            className="nav nav-pills kb-section-tabs bg-white border rounded-3 p-1 mb-3"
            role="tablist"
            aria-label="Match source"
          >
            <button
              type="button"
              role="tab"
              aria-selected={feedMode === 'demo'}
              className={`nav-link flex-fill py-2 ${feedMode === 'demo' ? 'active' : ''}`}
              onClick={() => setFeedMode('demo')}
            >
              Live Demo (WS)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={feedMode === 'real'}
              className={`nav-link flex-fill py-2 ${feedMode === 'real' ? 'active' : ''}`}
              onClick={() => setFeedMode('real')}
            >
              Real Matches (Sportmonks)
            </button>
          </div>

          {feedMode === 'demo' ? (
            <MatchCentre user={user} token={token} />
          ) : (
            <RealMatches user={user} token={token} />
          )}
        </main>
      </div>
    </>
  );
}
