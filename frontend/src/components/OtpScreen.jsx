import React, { useEffect, useState } from 'react';
import { resendOtp, verifyOtp } from '../api.js';

export default function OtpScreen({
  email,
  pendingToken,
  initialResendAfter = 60,
  notice = '',
  initialError = '',
  onVerified,
  onBack,
}) {
  const [otp, setOtp] = useState('');
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [error, setError] = useState(initialError);
  const [message, setMessage] = useState(notice);
  const [secondsLeft, setSecondsLeft] = useState(initialResendAfter);

  useEffect(() => {
    if (secondsLeft <= 0) return undefined;
    const timer = window.setInterval(() => {
      setSecondsLeft((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [secondsLeft]);

  async function handleVerify(event) {
    event.preventDefault();
    setError('');

    const code = otp.trim();
    if (!/^\d{6}$/.test(code)) {
      setError('Enter the 6-digit code from your email.');
      return;
    }

    setLoading(true);
    try {
      const result = await verifyOtp(email, code);
      onVerified(result.token, result.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleResend() {
    setError('');
    setMessage('');
    setResending(true);
    try {
      const result = await resendOtp(email, pendingToken);
      setOtp('');
      setSecondsLeft(result.resend_after ?? 60);
      setMessage('A new 6-digit code has been sent.');
    } catch (err) {
      setError(err.message);
    } finally {
      setResending(false);
    }
  }

  return (
    <div className="kb-auth-card p-3 p-sm-4">
      <div className="text-center mb-3">
        <h1 className="h4 fw-bold mb-1">Verify your email</h1>
        <p className="text-secondary small mb-0">
          Code sent to <strong className="text-dark">{email}</strong>
        </p>
      </div>

      {message && (
        <div className="alert alert-success py-2 px-3 small" role="status">
          {message}
        </div>
      )}

      {error && (
        <div className="alert alert-danger py-2 px-3 small" role="alert">
          {error}
        </div>
      )}

      <form onSubmit={handleVerify} noValidate>
        <div className="mb-3">
          <label htmlFor="otp-code" className="form-label fw-medium small">
            6-digit verification code
          </label>
          <input
            id="otp-code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            className="form-control kb-otp-input"
            placeholder="000000"
            value={otp}
            onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
            disabled={loading}
            autoFocus
            required
          />
          <div className="form-text">Expires in 5 minutes. Single use only.</div>
        </div>

        <button
          type="submit"
          className="btn kb-btn-primary w-100 py-2 mb-2"
          disabled={loading}
        >
          {loading ? (
            <>
              <span
                className="spinner-border spinner-border-sm me-2"
                role="status"
                aria-hidden="true"
              />
              Verifying...
            </>
          ) : (
            'Verify & continue'
          )}
        </button>
      </form>

      <div className="d-flex justify-content-between align-items-center mt-3 gap-2">
        <button
          type="button"
          className="btn btn-link btn-sm text-decoration-none p-0 text-secondary"
          onClick={onBack}
          disabled={loading || resending}
        >
          &larr; Back
        </button>

        <button
          type="button"
          className="btn btn-outline-secondary btn-sm"
          onClick={handleResend}
          disabled={secondsLeft > 0 || resending || loading}
        >
          {resending
            ? 'Sending...'
            : secondsLeft > 0
              ? `Resend in ${secondsLeft}s`
              : 'Resend code'}
        </button>
      </div>
    </div>
  );
}
