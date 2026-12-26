import React, { useCallback, useEffect, useState } from 'react';
import { fetchRealFixture, fetchRealLiveScores } from '../api.js';

function realChipClass(ball) {
  if (ball.is_wicket) return 'kb-ball-chip kb-ball-chip--wicket';
  if (ball.six) return 'kb-ball-chip kb-ball-chip--six';
  if (ball.four) return 'kb-ball-chip kb-ball-chip--four';
  if (ball.runs > 0 && ball.score_name?.toLowerCase().includes('wide')) {
    return 'kb-ball-chip kb-ball-chip--extra';
  }
  if (ball.runs > 0 && ball.score_name?.toLowerCase().includes('no ball')) {
    return 'kb-ball-chip kb-ball-chip--extra';
  }
  return 'kb-ball-chip';
}

function realChipLabel(ball) {
  if (ball.is_wicket) return 'W';
  if (ball.six) return '6';
  if (ball.four) return '4';
  const name = (ball.score_name || '').toLowerCase();
  if (name.includes('wide')) return 'WD';
  if (name.includes('no ball')) return 'NB';
  return String(ball.runs ?? 0);
}

export default function RealMatches() {
  const [matches, setMatches] = useState([]);
  const [configured, setConfigured] = useState(true);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState('');

  const loadList = useCallback(async () => {
    try {
      const resp = await fetchRealLiveScores();
      setConfigured(resp.configured !== false);
      const list = resp.matches || [];
      setMatches(list);
      setError('');
      setSelectedId((prev) => prev || (list[0]?.id ?? null));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingList(false);
    }
  }, []);

  const loadDetail = useCallback(async (fixtureId) => {
    if (!fixtureId) return;
    setLoadingDetail(true);
    try {
      const resp = await fetchRealFixture(fixtureId);
      setDetail(resp);
      setError('');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    loadList();
    const id = window.setInterval(loadList, 25000);
    return () => window.clearInterval(id);
  }, [loadList]);

  useEffect(() => {
    if (!selectedId) return undefined;
    loadDetail(selectedId);
    const id = window.setInterval(() => loadDetail(selectedId), 25000);
    return () => window.clearInterval(id);
  }, [selectedId, loadDetail]);

  if (loadingList) {
    return (
      <div className="card kb-home-card bg-white p-4 text-center">
        <div className="spinner-border text-success mx-auto mb-2" role="status" />
        <div className="small text-secondary">Fetching live matches from Sportmonks...</div>
      </div>
    );
  }

  if (!configured) {
    return (
      <div className="card kb-home-card bg-white p-4">
        <h2 className="h5 fw-bold mb-2">Real Matches (Sportmonks)</h2>
        <p className="text-secondary small mb-0">
          Set <code>SPORTMONKS_API_TOKEN</code> in your <code>.env</code> to enable live
          real-world cricket scores here.
        </p>
      </div>
    );
  }

  return (
    <div className="d-flex flex-column gap-3">
      {error && (
        <div className="alert alert-danger py-2 px-3 small mb-0" role="alert">
          {error}
        </div>
      )}

      <div className="card kb-home-card bg-white p-3">
        <div className="d-flex justify-content-between align-items-center mb-2 gap-2">
          <div>
            <h2 className="h6 fw-bold mb-0">Real Live Matches (Sportmonks)</h2>
            <div className="text-secondary" style={{ fontSize: '0.75rem' }}>
              Read-only &middot; cached 20s to protect API quota
            </div>
          </div>
          <button
            type="button"
            className="btn btn-outline-secondary btn-sm"
            onClick={() => {
              loadList();
              if (selectedId) loadDetail(selectedId);
            }}
          >
            Refresh
          </button>
        </div>

        {matches.length === 0 ? (
          <div className="alert alert-light border small mb-0">
            No real-world matches are live on Sportmonks right now. Switch back to{' '}
            <strong>Live Demo</strong> for the 24/7 simulated match.
          </div>
        ) : (
          <div className="d-flex flex-column gap-2">
            {matches.map((m) => (
              <button
                key={m.id}
                type="button"
                className={`text-start btn border rounded-3 p-3 ${
                  selectedId === m.id ? 'border-success bg-success-subtle' : 'bg-white'
                }`}
                onClick={() => setSelectedId(m.id)}
              >
                <div className="d-flex justify-content-between align-items-center gap-2 mb-1">
                  <span className="fw-bold">{m.title}</span>
                  <span className="badge text-bg-danger">{m.status || 'LIVE'}</span>
                </div>
                <div className="small text-dark">
                  {(m.runs || []).map((r) => (
                    <span key={r.inning} className="me-3">
                      <strong>{r.team}</strong> {r.score}/{r.wickets} ({r.overs})
                    </span>
                  ))}
                </div>
                {m.note && <div className="small text-secondary mt-1">{m.note}</div>}
              </button>
            ))}
          </div>
        )}
      </div>

      {selectedId && (
        <div className="card kb-home-card bg-white p-3">
          <div className="d-flex justify-content-between align-items-center mb-3">
            <h3 className="h6 fw-bold mb-0">
              {detail?.match ? `${detail.match.title} — Recent balls` : 'Match details'}
            </h3>
            {loadingDetail && (
              <span className="spinner-border spinner-border-sm text-success" role="status" />
            )}
          </div>

          {!detail ? (
            <div className="small text-secondary">Loading ball-by-ball details...</div>
          ) : (detail.balls || []).length === 0 ? (
            <div className="small text-secondary">No ball-by-ball data returned yet.</div>
          ) : (
            <div className="kb-feed-scroll">
              {detail.balls.map((b) => (
                <div
                  key={b.id}
                  className="kb-ball-row py-2 d-flex align-items-center gap-3"
                >
                  <div className="text-center fw-bold small" style={{ minWidth: '40px' }}>
                    {b.ball}
                  </div>
                  <span className={realChipClass(b)}>{realChipLabel(b)}</span>
                  <div className="flex-grow-1 min-w-0">
                    <div className="small fw-semibold text-truncate">
                      {b.bowler} to {b.batter}
                    </div>
                    <div className="small text-secondary">
                      {b.score_name}
                      {b.team ? ` · ${b.team}` : ''}
                    </div>
                  </div>
                  <div className="text-end small fw-semibold" style={{ minWidth: '30px' }}>
                    +{b.runs}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
