export const API_BASE = (import.meta.env.VITE_API_URL || '').trim().replace(/\/+$/, '');

export function getWsBase() {
  if (API_BASE) {
    return API_BASE.replace(/^http/i, 'ws');
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}`;
}

async function requestJson(path, { method = 'GET', body, token } = {}) {
  const headers = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error('Network error. Please check your connection and try again.');
  }

  let data = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    data = await response.json();
  }

  if (!response.ok) {
    const detail = data?.detail;
    if (typeof detail === 'string') {
      throw new Error(detail);
    }
    if (Array.isArray(detail) && detail[0]?.msg) {
      throw new Error(detail[0].msg);
    }
    if (!data && response.status >= 500) {
      throw new Error('Backend server is unreachable or starting up. Please retry.');
    }
    throw new Error(`Request failed (${response.status})`);
  }

  return data;
}

export function login(email, password) {
  return requestJson('/api/auth/login', {
    method: 'POST',
    body: { email, password },
  });
}

export function signup(name, email, password) {
  return requestJson('/api/auth/signup', {
    method: 'POST',
    body: { name, email, password },
  });
}

export function fetchMe(token) {
  return requestJson('/api/auth/me', { token });
}

export function fetchMatches() {
  return requestJson('/api/matches');
}

export function fetchBalls(matchId, since = 0) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/balls?since=${since}`);
}

export function simulateBall(matchId, token) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/simulate`, {
    method: 'POST',
    token,
  });
}

export function fetchRealLiveScores() {
  return requestJson('/api/real/livescores');
}

export function fetchRealFixture(fixtureId) {
  return requestJson(`/api/real/fixtures/${encodeURIComponent(fixtureId)}`);
}

export function fetchRealCommentary(fixtureId, limit = 6) {
  return requestJson(`/api/real/fixtures/${encodeURIComponent(fixtureId)}/commentary`, {
    method: 'POST',
    body: { limit },
  });
}

export function askRealFixture(fixtureId, question) {
  return requestJson(`/api/real/fixtures/${encodeURIComponent(fixtureId)}/ask`, {
    method: 'POST',
    body: { question },
  });
}

export function submitPrediction(matchId, { innings, over, bucket }, token) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/predictions`, {
    method: 'POST',
    body: { innings, over, bucket },
    token,
  });
}

export function fetchMyPredictions(matchId, token) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/predictions/me`, {
    token,
  });
}

export function fetchLeaderboard(matchId) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/leaderboard`);
}

export function askMatch(matchId, question) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/ask`, {
    method: 'POST',
    body: { question },
  });
}

export function fetchChatHistory(matchId, limit = 50) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/chat?limit=${limit}`);
}

export function postChatMessage(matchId, text, token) {
  return requestJson(`/api/matches/${encodeURIComponent(matchId)}/chat`, {
    method: 'POST',
    body: { text },
    token,
  });
}
