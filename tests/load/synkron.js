import { check, sleep } from 'k6';
import http from 'k6/http';
import { Counter, Rate, Trend } from 'k6/metrics';

const baseUrl = (__ENV.SYNKRON_LOAD_URL || 'https://localhost:8443').replace(/\/+$/, '');
const sessionCookie = __ENV.SYNKRON_LOAD_COOKIE || '__Host-synkron_session';

const baseline = { executor: 'constant-vus', vus: 2, duration: '30s' };
const profiles = {
  smoke: { executor: 'shared-iterations', vus: 1, iterations: 3, maxDuration: '30s' },
  baseline,
  load: {
    executor: 'ramping-vus',
    startVUs: 2,
    stages: [
      { duration: '10s', target: 10 },
      { duration: '25s', target: 10 },
      { duration: '10s', target: 25 },
      { duration: '25s', target: 25 },
    ],
  },
  stress: {
    executor: 'ramping-vus',
    startVUs: 25,
    stages: [
      { duration: '10s', target: 50 },
      { duration: '30s', target: 50 },
      { duration: '10s', target: 2 },
    ],
  },
  recovery: baseline,
};
const profile = __ENV.SYNKRON_LOAD_PROFILE || 'smoke';

if (profile !== 'suite' && !Object.prototype.hasOwnProperty.call(profiles, profile)) {
  throw new Error('Elige un perfil de k6: smoke, baseline, load, stress, recovery o suite.');
}

// Cada fase reserva dos segundos para terminar las iteraciones en curso.
const suite = {
  baseline: { ...profiles.baseline, gracefulStop: '2s' },
  load: { ...profiles.load, startTime: '32s', gracefulStop: '2s' },
  stress: { ...profiles.stress, startTime: '104s', gracefulStop: '2s' },
  recovery: { ...profiles.recovery, startTime: '156s', gracefulStop: '2s' },
};

const requests = new Counter('synkron_requests');
const requestDuration = new Trend('synkron_http_duration', true);
const unexpectedHttp = new Rate('synkron_http_unexpected');
const serverErrors = new Rate('synkron_http_5xx');
const transportErrors = new Rate('synkron_transport_errors');

export const options = {
  scenarios: profile === 'suite' ? suite : { [profile]: profiles[profile] },
  summaryTrendStats: ['avg', 'min', 'max', 'p(95)', 'p(99)'],
  thresholds: profile === 'smoke' ? { checks: ['rate==1'] } : {},
};

export function setup() {
  const email = __ENV.SYNKRON_LOAD_EMAIL;
  const password = __ENV.SYNKRON_LOAD_PASSWORD;

  if (!email || !password) {
    throw new Error('Configura el correo y la contraseña de una cuenta de prueba de Synkron.');
  }

  if (!/^https:\/\/[^/?#@]+$/.test(baseUrl)) {
    throw new Error('SYNKRON_LOAD_URL debe ser el origen HTTPS de Synkron.');
  }

  const csrf = http.get(`${baseUrl}/api/v1/auth/csrf`, { redirects: 0 });
  if (csrf.status !== 200) {
    throw new Error(`No se pudo obtener el token CSRF (HTTP ${csrf.status}).`);
  }

  const csrfToken = csrf.json('csrf_token');
  if (typeof csrfToken !== 'string' || csrfToken.length === 0) {
    throw new Error('La respuesta del endpoint CSRF no contiene el token esperado.');
  }

  const login = http.post(
    `${baseUrl}/api/v1/auth/login`,
    JSON.stringify({ email, password }),
    {
      redirects: 0,
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfToken,
        Origin: baseUrl,
      },
    },
  );

  if (login.status === 429) {
    const retryAfter = login.headers['Retry-After'];
    const wait = retryAfter ? ` Espera ${retryAfter} segundos.` : '';
    throw new Error(`El inicio de sesión alcanzó el límite de intentos (HTTP 429).${wait}`);
  }

  if (login.status !== 200) {
    throw new Error(`No se pudo iniciar sesión con la cuenta de prueba (HTTP ${login.status}).`);
  }

  const session = login.cookies[sessionCookie]?.[0]?.value;
  if (!session) {
    throw new Error('El inicio de sesión no devolvió la cookie de sesión esperada.');
  }

  return { session };
}

function isActivityList(response) {
  if (response.status !== 200) return false;

  try {
    return Array.isArray(response.json());
  } catch {
    return false;
  }
}

function requestPage(path, route, cookies) {
  const tags = { route };
  const response = http.get(`${baseUrl}${path}`, {
    redirects: 0,
    timeout: '5s',
    cookies,
    tags,
  });

  requests.add(1, tags);
  transportErrors.add(response.status === 0, tags);
  unexpectedHttp.add(response.status > 0 && response.status !== 200, tags);
  serverErrors.add(response.status >= 500 && response.status < 600, tags);
  if (response.status > 0) requestDuration.add(response.timings.duration, tags);

  return response;
}

export default function ({ session }) {
  const page = requestPage('/', 'home', {});

  check(page, {
    'la portada responde con HTML': (response) =>
      response.status === 200 && (response.headers['Content-Type'] || '').includes('text/html'),
  });

  const activities = requestPage('/api/v1/activities?limit=20', 'activities', {
    [sessionCookie]: session,
  });

  check(activities, { 'la agenda responde con una lista': isActivityList });

  if (profile !== 'smoke') sleep(0.5);
}
