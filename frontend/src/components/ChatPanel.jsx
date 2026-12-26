import React, { useEffect, useRef, useState } from 'react';
import { postChatMessage } from '../api.js';

function decodeHtmlEntities(str) {
  if (!str) return '';
  return str
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, '&');
}

function formatTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export default function ChatPanel({ matchId, token, messages, user }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length]);

  async function handleSend(event) {
    event.preventDefault();
    const clean = text.trim();
    if (!clean) return;
    setError('');
    setSending(true);
    try {
      await postChatMessage(matchId, clean, token);
      setText('');
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="d-flex flex-column gap-3">
      <div className="d-flex justify-content-between align-items-center">
        <div>
          <h2 className="h6 fw-bold mb-0">Public Fan Chat</h2>
          <div className="text-secondary" style={{ fontSize: '0.72rem' }}>
            Live over WebSocket &middot; Max 5 messages / 10s &middot; Moderated
          </div>
        </div>
        <span className="badge text-bg-light border text-dark">
          {messages.length} msg
        </span>
      </div>

      <div
        className="border rounded-3 bg-light p-2 p-sm-3 kb-feed-scroll"
        style={{ minHeight: '220px', maxHeight: '340px' }}
        aria-live="polite"
      >
        {messages.length === 0 ? (
          <div className="text-center text-secondary small py-5">
            No messages yet. Say hi to fellow fans!
          </div>
        ) : (
          <div className="d-flex flex-column gap-2">
            {messages.map((m) => {
              const mine = m.userId === user?.id;
              return (
                <div
                  key={m.id}
                  className={`p-2 rounded-3 ${
                    mine ? 'bg-success-subtle align-self-end' : 'bg-white border align-self-start'
                  }`}
                  style={{ maxWidth: '88%' }}
                >
                  <div className="d-flex justify-content-between gap-3 mb-1">
                    <span className="fw-bold" style={{ fontSize: '0.72rem' }}>
                      {decodeHtmlEntities(m.name)}
                    </span>
                    <span className="text-secondary" style={{ fontSize: '0.68rem' }}>
                      {formatTime(m.timestamp)}
                    </span>
                  </div>
                  {/* React safely escapes text nodes (never uses dangerouslySetInnerHTML). */}
                  <div className="small text-break">{decodeHtmlEntities(m.text)}</div>
                </div>
              );
            })}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      {error && (
        <div className="alert alert-danger py-2 px-3 small mb-0" role="alert">
          {error}
        </div>
      )}

      <form onSubmit={handleSend} className="input-group">
        <label htmlFor="chat-input" className="visually-hidden">
          Send a public chat message
        </label>
        <input
          id="chat-input"
          type="text"
          className="form-control"
          placeholder="Cheer for your team..."
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={300}
          disabled={sending}
        />
        <button
          type="submit"
          className="btn kb-btn-primary"
          disabled={sending || !text.trim()}
        >
          {sending ? 'Sending...' : 'Send'}
        </button>
      </form>
    </div>
  );
}
