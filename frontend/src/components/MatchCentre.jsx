import React, { useCallback, useEffect, useRef, useState } from 'react';
import { fetchChatHistory, fetchMatches, simulateBall } from '../api.js';
import useVoiceCommentary from '../useVoiceCommentary.js';
import AskPanel from './AskPanel.jsx';
import ChatPanel from './ChatPanel.jsx';
import PredictionsPanel from './PredictionsPanel.jsx';

const MATCH_ID = 'demo';
const BACKOFF_INITIAL_MS = 1000;
const BACKOFF_MAX_MS = 10000;

function chipClass(ball) {
  if (ball.is_wicket) return 'kb-ball-chip kb-ball-chip--wicket';
  if (
    ball.extra_type === 'wide' ||
    ball.extra_type === 'noball' ||
    ball.extra_type === 'bye' ||
    ball.extra_type === 'legbye'
  ) {
    return 'kb-ball-chip kb-ball-chip--extra';
  }
  if (ball.runs_off_bat === 6) return 'kb-ball-chip kb-ball-chip--six';
  if (ball.runs_off_bat === 4) return 'kb-ball-chip kb-ball-chip--four';
  return 'kb-ball-chip';
}

function formatInningsLine(inn) {
  return `${inn.runs}/${inn.wickets} (${inn.overs})`;
}

function buildWsUrl(matchId, since) {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/ws?matchId=${encodeURIComponent(matchId)}&since=${since}`;
}

export default function MatchCentre({ user, token }) {
  const [match, setMatch] = useState(null);
  const [balls, setBalls] = useState([]);
  const [commentaryBySeq, setCommentaryBySeq] = useState({});
  const [chatMessages, setChatMessages] = useState([]);
  const [leaderboardTick, setLeaderboardTick] = useState(0);
  const [activeTab, setActiveTab] = useState('feed'); // 'feed' | 'scorecard' | 'predict' | 'ask' | 'chat'
  const [connStatus, setConnStatus] = useState('connecting');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [simulating, setSimulating] = useState(false);

  const lastSeqRef = useRef(0);
  const seenSeqsRef = useRef(new Set());
  const seenChatIdsRef = useRef(new Set());
  const refreshTimerRef = useRef(null);
  const voice = useVoiceCommentary();
  const voiceEnabledRef = useRef(false);

  useEffect(() => {
    voiceEnabledRef.current = voice.enabled;
  }, [voice.enabled]);

  const mergeBall = useCallback((incoming) => {
    if (!incoming || incoming.seq == null) return false;
    const seq = Number(incoming.seq);
    if (seenSeqsRef.current.has(seq)) {
      return false;
    }
    seenSeqsRef.current.add(seq);
    if (seq > lastSeqRef.current) {
      lastSeqRef.current = seq;
    }
    setBalls((prev) => {
      const next = [incoming, ...prev];
      next.sort((a, b) => b.seq - a.seq);
      return next.slice(0, 80);
    });
    return true;
  }, []);

  const mergeChatMessage = useCallback((incoming) => {
    if (!incoming || !incoming.id) return;
    if (seenChatIdsRef.current.has(incoming.id)) return;
    seenChatIdsRef.current.add(incoming.id);
    setChatMessages((prev) => [...prev.slice(-99), incoming]);
  }, []);

  const refreshMatch = useCallback(async () => {
    try {
      const matchResp = await fetchMatches();
      const found =
        (matchResp.matches || []).find((m) => m.matchId === MATCH_ID) ||
        matchResp.matches?.[0] ||
        null;
      setMatch(found);
      setError('');
    } catch (err) {
      setError(err.message || 'Could not load live match data.');
    } finally {
      setLoading(false);
    }
  }, []);

  const scheduleMatchRefresh = useCallback(() => {
    if (refreshTimerRef.current) return;
    refreshTimerRef.current = window.setTimeout(() => {
      refreshTimerRef.current = null;
      refreshMatch();
    }, 150);
  }, [refreshMatch]);

  useEffect(() => {
    let active = true;
    let ws = null;
    let reconnectTimer = null;
    let backoffMs = BACKOFF_INITIAL_MS;

    refreshMatch();
    fetchChatHistory(MATCH_ID, 50)
      .then((resp) => {
        if (!active) return;
        for (const m of resp.messages || []) {
          mergeChatMessage(m);
        }
      })
      .catch(() => {});

    async function initAndConnect() {
      // On first mount, replay only the latest 40 balls so high-seq matches load fast.
      if (lastSeqRef.current === 0) {
        try {
          const resp = await fetchMatches();
          const found =
            (resp.matches || []).find((m) => m.matchId === MATCH_ID) ||
            resp.matches?.[0];
          if (found && found.last_seq > 40) {
            lastSeqRef.current = found.last_seq - 40;
          }
        } catch {
          // Fall back to since=0
        }
      }
      connect();
    }

    function connect() {
      if (!active) return;
      const since = lastSeqRef.current;
      ws = new WebSocket(buildWsUrl(MATCH_ID, since));

      ws.onopen = () => {
        if (!active) return;
        backoffMs = BACKOFF_INITIAL_MS;
        setConnStatus('live');
        setError('');
      };

      ws.onmessage = (event) => {
        if (!active) return;
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }
        if (msg.type === 'ball') {
          const isNew = mergeBall(msg);
          if (isNew) {
            scheduleMatchRefresh();
            if (msg.ball_in_over === 1 || msg.is_wicket) {
              setLeaderboardTick((t) => t + 1);
            }
          }
        } else if (msg.type === 'commentary' && msg.seq != null && msg.text) {
          setCommentaryBySeq((prev) => ({
            ...prev,
            [msg.seq]: { text: msg.text, source: msg.source || 'template' },
          }));
          if (voiceEnabledRef.current) {
            voice.speak(msg.text);
          }
        } else if (msg.type === 'chat') {
          mergeChatMessage(msg);
        } else if (msg.type === 'leaderboard') {
          setLeaderboardTick((t) => t + 1);
        }
      };

      ws.onerror = () => {};

      ws.onclose = () => {
        if (!active) return;
        setConnStatus('reconnecting');
        const jitter = Math.floor(Math.random() * 250);
        const delay = Math.min(BACKOFF_MAX_MS, backoffMs) + jitter;
        backoffMs = Math.min(BACKOFF_MAX_MS, backoffMs * 2);
        reconnectTimer = window.setTimeout(connect, delay);
      };
    }

    initAndConnect();

    return () => {
      active = false;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      if (refreshTimerRef.current) {
        window.clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      if (ws) ws.close();
    };
  }, [mergeBall, mergeChatMessage, refreshMatch, scheduleMatchRefresh, voice.speak]);

  async function handleSimulate() {
    setSimulating(true);
    setError('');
    try {
      const res = await simulateBall(MATCH_ID, token);
      if (res.ball) mergeBall(res.ball);
      if (res.match) setMatch(res.match);
    } catch (err) {
      setError(err.message);
    } finally {
      setSimulating(false);
    }
  }

  if (loading) {
    return (
      <div className="card kb-home-card bg-white p-4 text-center">
        <div className="spinner-border text-success mx-auto mb-2" role="status" />
        <div className="small text-secondary">Loading live match centre...</div>
      </div>
    );
  }

  if (!match) {
    return (
      <div className="alert alert-warning" role="alert">
        {error || 'No live match found yet.'}
      </div>
    );
  }

  const inningsList = match.innings_scores || [];
  const activeInnings =
    inningsList.find((i) => i.innings === match.innings) ||
    inningsList[inningsList.length - 1];
  const strikerStats = activeInnings?.batters?.find((b) => b.name === match.striker);
  const nonStrikerStats = activeInnings?.batters?.find((b) => b.name === match.non_striker);
  const bowlerStats = activeInnings?.bowlers?.find((b) => b.name === match.current_bowler);

  const currentCycleBalls = balls.filter((b) => b.cycle === match.cycle);
  const overChips = activeInnings?.current_over_balls || [];

  const requiredRuns =
    match.target != null ? Math.max(0, match.target - match.runs) : null;
  const ballsLeft =
    activeInnings != null
      ? Math.max(0, match.max_overs * 6 - (activeInnings.legal_balls || 0))
      : null;

  const statusLabel =
    connStatus === 'reconnecting'
      ? 'Reconnecting'
      : connStatus === 'connecting'
        ? 'Connecting'
        : match.status === 'completed'
          ? 'Final'
          : 'Live';

  const tabs = [
    { id: 'feed', label: `Feed (${currentCycleBalls.length})` },
    { id: 'scorecard', label: 'Scorecard' },
    { id: 'predict', label: 'Predict' },
    { id: 'ask', label: 'Ask AI' },
    { id: 'chat', label: `Chat (${chatMessages.length})` },
  ];

  return (
    <div className="d-flex flex-column gap-3">
      {connStatus === 'reconnecting' && (
        <div className="alert alert-warning py-2 px-3 small mb-0" role="status">
          Connection lost — reconnecting automatically and catching up missed balls...
        </div>
      )}

      {error && (
        <div className="alert alert-danger py-2 px-3 small mb-0" role="alert">
          {error}
        </div>
      )}

      {/* Hero Scoreboard */}
      <section className="kb-hero-score p-3 p-sm-4" aria-label="Live scoreboard">
        <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
          <div className="d-flex align-items-center gap-2 flex-wrap">
            <span className="kb-live-pill">
              <span
                className="kb-live-dot"
                style={{
                  background:
                    connStatus === 'reconnecting'
                      ? '#f5b700'
                      : connStatus === 'connecting'
                        ? '#adb5bd'
                        : '#ff4d4f',
                }}
                aria-hidden="true"
              />
              {statusLabel}
            </span>
            <span className="badge text-bg-light text-dark">
              {match.team_a.code} vs {match.team_b.code}
            </span>
            <span className="small opacity-75">
              Cycle #{match.cycle} &middot; {match.max_overs}-over match
            </span>
          </div>

          <div className="d-flex gap-2 align-items-center">
            {voice.supported && (
              <button
                type="button"
                className={`btn btn-sm fw-semibold ${
                  voice.enabled ? 'btn-warning text-dark' : 'btn-outline-light'
                }`}
                onClick={voice.toggle}
              >
                {voice.enabled ? 'Voice ON' : 'Voice OFF'}
              </button>
            )}
            {user.role === 'admin' && (
              <button
                type="button"
                className="btn btn-warning btn-sm fw-semibold"
                onClick={handleSimulate}
                disabled={simulating}
              >
                {simulating ? 'Simulating...' : 'Simulate ball'}
              </button>
            )}
          </div>
        </div>

        <div className="row g-3 align-items-end">
          <div className="col-12 col-sm-7">
            <div className="small text-uppercase opacity-75 fw-semibold">
              {match.batting_team} batting &middot; Innings {match.innings}
            </div>
            <div className="display-5 fw-bold mb-1" aria-live="polite">
              {match.runs}/{match.wickets}
              <span className="fs-5 fw-normal opacity-75 ms-2">
                ({match.overs}/{match.max_overs} ov)
              </span>
            </div>
            <div className="d-flex flex-wrap gap-3 small opacity-90">
              <span>CRR: <strong>{Number(match.run_rate).toFixed(2)}</strong></span>
              {match.target != null && (
                <span>
                  Target: <strong>{match.target}</strong>
                </span>
              )}
              {match.innings === 2 && match.status !== 'completed' && requiredRuns != null && (
                <span>
                  Need <strong>{requiredRuns}</strong> off <strong>{ballsLeft}</strong> ball(s)
                </span>
              )}
            </div>
            {match.result && (
              <div className="mt-2 badge text-bg-warning text-dark fs-6">
                {match.result}
              </div>
            )}
          </div>

          <div className="col-12 col-sm-5">
            {inningsList.length > 0 && (
              <div className="kb-crease-box small">
                {inningsList.map((inn) => (
                  <div
                    key={inn.innings}
                    className="d-flex justify-content-between align-items-center"
                  >
                    <span className="fw-semibold">
                      {inn.batting_team} (Inn {inn.innings})
                    </span>
                    <span>{formatInningsLine(inn)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="row g-2 mt-3">
          <div className="col-12 col-md-4">
            <div className="kb-crease-box small h-100">
              <div className="opacity-75 text-uppercase" style={{ fontSize: '0.68rem' }}>
                Striker *
              </div>
              <div className="d-flex justify-content-between">
                <span className="fw-semibold">{match.striker}</span>
                <span>
                  {strikerStats ? `${strikerStats.runs} (${strikerStats.balls})` : '0 (0)'}
                </span>
              </div>
            </div>
          </div>
          <div className="col-12 col-md-4">
            <div className="kb-crease-box small h-100">
              <div className="opacity-75 text-uppercase" style={{ fontSize: '0.68rem' }}>
                Non-striker
              </div>
              <div className="d-flex justify-content-between">
                <span className="fw-semibold">{match.non_striker}</span>
                <span>
                  {nonStrikerStats
                    ? `${nonStrikerStats.runs} (${nonStrikerStats.balls})`
                    : '0 (0)'}
                </span>
              </div>
            </div>
          </div>
          <div className="col-12 col-md-4">
            <div className="kb-crease-box small h-100">
              <div className="opacity-75 text-uppercase" style={{ fontSize: '0.68rem' }}>
                Bowler
              </div>
              <div className="d-flex justify-content-between">
                <span className="fw-semibold">{match.current_bowler}</span>
                <span>
                  {bowlerStats
                    ? `${bowlerStats.wickets}/${bowlerStats.runs} (${bowlerStats.overs})`
                    : '0/0 (0.0)'}
                </span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* This over chip strip */}
      <section className="card kb-home-card bg-white p-3" aria-label="Current over">
        <div className="d-flex flex-wrap align-items-center justify-content-between gap-2">
          <div className="d-flex align-items-center gap-2 flex-wrap">
            <span className="small fw-bold text-uppercase text-secondary">
              Over {match.over}
            </span>
            {overChips.length === 0 ? (
              <span className="small text-secondary">Waiting for first ball...</span>
            ) : (
              overChips.map((c, idx) => (
                <span
                  key={`${c.seq ?? idx}`}
                  className={chipClass({
                    is_wicket: c.is_wicket,
                    extra_type: c.extra_type,
                    runs_off_bat: c.runs,
                  })}
                  title={c.label}
                >
                  {c.label}
                </span>
              ))
            )}
          </div>
          <span className="small text-secondary">Seq #{match.last_seq}</span>
        </div>
      </section>

      {/* Navigation Tabs */}
      <div className="card kb-home-card bg-white p-3">
        <div
          className="nav nav-pills kb-section-tabs bg-light rounded-3 p-1 mb-3 flex-nowrap overflow-auto gap-1"
          role="tablist"
        >
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={activeTab === t.id}
              className={`nav-link flex-fill text-nowrap py-2 px-2 small ${
                activeTab === t.id ? 'active' : ''
              }`}
              onClick={() => setActiveTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>

        {activeTab === 'feed' && (
          currentCycleBalls.length === 0 ? (
            <div className="text-center text-secondary py-4 small">
              Waiting for the next delivery...
            </div>
          ) : (
            <div className="kb-feed-scroll">
              {currentCycleBalls.map((b) => {
                const comm = commentaryBySeq[b.seq];
                return (
                  <div
                    key={b.seq}
                    className="kb-ball-row py-2 d-flex align-items-start gap-3"
                  >
                    <div className="text-center pt-1" style={{ minWidth: '46px' }}>
                      <div className="fw-bold small">{b.over_label.split(' ')[0]}</div>
                      <div className="text-secondary" style={{ fontSize: '0.68rem' }}>
                        #{b.seq}
                      </div>
                    </div>
                    <span className={`${chipClass(b)} mt-1`}>{b.label}</span>
                    <div className="flex-grow-1 min-w-0">
                      <div className="small fw-semibold text-truncate">
                        {b.bowler} to {b.batter}
                      </div>
                      <div className="small text-secondary">{b.description}</div>
                      {comm && (
                        <div className="small text-success mt-1 fst-italic">
                          {comm.text}
                        </div>
                      )}
                    </div>
                    <div className="text-end small fw-semibold pt-1 d-flex flex-column align-items-end gap-1" style={{ minWidth: '54px' }}>
                      <span>+{b.total_runs}</span>
                      {voice.supported && (
                        <button
                          type="button"
                          className="btn btn-outline-secondary btn-sm py-0 px-1"
                          style={{ fontSize: '0.68rem' }}
                          onClick={() => voice.speak(comm?.text || b.description)}
                          aria-label="Play voice commentary"
                        >
                          Listen
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )
        )}

        {activeTab === 'scorecard' && (
          <div className="d-flex flex-column gap-4">
            {inningsList.map((inn) => (
              <div key={inn.innings}>
                <div className="d-flex justify-content-between align-items-center mb-2">
                  <h2 className="h6 fw-bold mb-0">
                    Innings {inn.innings}: {inn.batting_team_name} ({inn.batting_team})
                  </h2>
                  <span className="badge text-bg-success">
                    {formatInningsLine(inn)} &middot; RR {Number(inn.run_rate).toFixed(2)}
                  </span>
                </div>

                <div className="table-responsive mb-2">
                  <table className="table table-sm table-striped align-middle mb-0 small">
                    <thead>
                      <tr>
                        <th>Batter</th>
                        <th className="text-end">R</th>
                        <th className="text-end">B</th>
                        <th className="text-end">4s</th>
                        <th className="text-end">6s</th>
                        <th className="text-end">SR</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inn.batters.map((bt) => (
                        <tr key={bt.name}>
                          <td>
                            <div className="fw-semibold">
                              {bt.name}
                              {!bt.out && bt.name === match.striker && inn.innings === match.innings
                                ? ' *'
                                : ''}
                            </div>
                            <div className="text-secondary" style={{ fontSize: '0.72rem' }}>
                              {bt.dismissal}
                            </div>
                          </td>
                          <td className="text-end fw-semibold">{bt.runs}</td>
                          <td className="text-end">{bt.balls}</td>
                          <td className="text-end">{bt.fours}</td>
                          <td className="text-end">{bt.sixes}</td>
                          <td className="text-end">{Number(bt.strike_rate).toFixed(1)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="small text-secondary mb-3">
                  Extras: <strong>{inn.extras.total}</strong>{' '}
                  (WD {inn.extras.wide}, NB {inn.extras.noball}, B {inn.extras.bye}, LB{' '}
                  {inn.extras.legbye})
                </div>

                <div className="table-responsive">
                  <table className="table table-sm table-striped align-middle mb-0 small">
                    <thead>
                      <tr>
                        <th>Bowler</th>
                        <th className="text-end">O</th>
                        <th className="text-end">R</th>
                        <th className="text-end">W</th>
                        <th className="text-end">Econ</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inn.bowlers.map((bw) => (
                        <tr key={bw.name}>
                          <td className="fw-semibold">{bw.name}</td>
                          <td className="text-end">{bw.overs}</td>
                          <td className="text-end">{bw.runs}</td>
                          <td className="text-end fw-semibold">{bw.wickets}</td>
                          <td className="text-end">{Number(bw.economy).toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        )}

        {activeTab === 'predict' && (
          <PredictionsPanel
            matchId={MATCH_ID}
            token={token}
            refreshKey={leaderboardTick}
            currentCycle={match.cycle}
          />
        )}

        {activeTab === 'ask' && <AskPanel matchId={MATCH_ID} />}

        {activeTab === 'chat' && (
          <ChatPanel
            matchId={MATCH_ID}
            token={token}
            messages={chatMessages}
            user={user}
          />
        )}
      </div>
    </div>
  );
}
