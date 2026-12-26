import React, { useState } from 'react';
import { login, requestSignupOtp, resendOtp } from '../api.js';

export default function AuthScreen({ onAuthenticated, onRequireOtp }) {
  const [mode, setMode] = useState('signin'); // 'signin' | 'signup'
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  function switchMode(nextMode) {
    setMode(nextMode);
    setError('');
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');

    const cleanEmail = email.trim();
    if (!cleanEmail || !password) {
      setError('Please enter your email and password.');
      return;
    }
    if (mode === 'signup') {
      if (!name.trim()) {
        setError('Please enter your name.');
        return;
      }
      if (password.length < 6) {
        setError('Password must be at least 6 characters.');
        return;
      }
    }

    setLoading(true);
    try {
      if (mode === 'signin') {
        const result = await login(cleanEmail, password);
        if (!result.user.email_verified) {
          // Do not enter the app until OTP verification succeeds.
          let initialError = '';
          let resendAfter = 60;
          try {
            const otpResp = await resendOtp(result.user.email, result.token);
            resendAfter = otpResp.resend_after ?? 60;
          } catch (otpErr) {
            initialError = otpErr.message;
            resendAfter = 0;
          }
          onRequireOtp({
            email: result.user.email,
            pendingToken: result.token,
            resendAfter,
            notice: 'Please verify your email to continue.',
            initialError,
          });
          return;
        }
        onAuthenticated(result.token, result.user);
      } else {
        const result = await requestSignupOtp(name.trim(), cleanEmail, password);
        onRequireOtp({
          email: result.email || cleanEmail,
          pendingToken: null,
          resendAfter: result.resend_after ?? 60,
          notice: 'We sent a 6-digit verification code to your email.',
          initialError: '',
        });
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="kb-auth-card p-3 p-sm-4">
      <div className="text-center mb-3">
        <div className="d-inline-flex align-items-center gap-2 mb-1">
          <span className="kb-cricket-ball kb-cricket-ball--lg" aria-hidden="true" />
          <span className="kb-brand-title fs-2">Krikbuzz Live</span>
        </div>
        <p className="text-secondary small mb-0">
          Real-time cricket scores, predictions &amp; AI insights
        </p>
      </div>

      <div className="nav nav-pills nav-fill bg-light rounded-3 p-1 mb-3" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'signin'}
          className={`nav-link kb-tab-btn py-2 ${mode === 'signin' ? 'active' : ''}`}
          onClick={() => switchMode('signin')}
          disabled={loading}
        >
          Sign in
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'signup'}
          className={`nav-link kb-tab-btn py-2 ${mode === 'signup' ? 'active' : ''}`}
          onClick={() => switchMode('signup')}
          disabled={loading}
        >
          Sign up
        </button>
      </div>

      {error && (
        <div className="alert alert-danger py-2 px-3 small" role="alert">
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate>
        {mode === 'signup' && (
          <div className="mb-3">
            <label htmlFor="auth-name" className="form-label fw-medium small">
              Name
            </label>
            <input
              id="auth-name"
              type="text"
              className="form-control"
              placeholder="Your name"
              autoComplete="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              disabled={loading}
              required
            />
          </div>
        )}

        <div className="mb-3">
          <label htmlFor="auth-email" className="form-label fw-medium small">
            Email address
          </label>
          <input
            id="auth-email"
            type="email"
            className="form-control"
            placeholder="you@example.com"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={loading}
            required
          />
        </div>

        <div className="mb-4">
          <label htmlFor="auth-password" className="form-label fw-medium small">
            Password
          </label>
          <input
            id="auth-password"
            type="password"
            className="form-control"
            placeholder={mode === 'signup' ? 'At least 6 characters' : 'Your password'}
            autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={loading}
            required
          />
        </div>

        <button
          type="submit"
          className="btn kb-btn-primary w-100 py-2"
          disabled={loading}
        >
          {loading ? (
            <>
              <span
                className="spinner-border spinner-border-sm me-2"
                role="status"
                aria-hidden="true"
              />
              {mode === 'signin' ? 'Signing in...' : 'Sending code...'}
            </>
          ) : mode === 'signin' ? (
            'Sign in'
          ) : (
            'Create account'
          )}
        </button>
      </form>
    </div>
  );
}
