// User journeys of PetClinic, through the API gateway, shared by every scenario.
//
// Each request carries a "name" tag without IDs, e.g. "GET /api/customer/owners/{id}":
// the metrics then have one series per route, not one per owner.
import http from 'k6/http';
import { check, group, sleep } from 'k6';

// Inside the cluster by default (the Service of api-gateway, without Traefik). Set
// BASE_URL=https://petclinic.homelab.local to go through the ingress instead.
export const BASE_URL = __ENV.BASE_URL || 'http://api-gateway.petclinic.svc:8080';

const JSON_PARAMS = { headers: { 'Content-Type': 'application/json' } };

const FIRST_NAMES = ['Alice', 'Bruno', 'Chloé', 'David', 'Emma', 'Farid', 'Gaëlle', 'Hugo', 'Inès', 'Jules'];
const LAST_NAMES = ['Martin', 'Bernard', 'Dubois', 'Thomas', 'Robert', 'Petit', 'Durand', 'Leroy', 'Moreau', 'Simon'];
const CITIES = ['Lyon', 'Lille', 'Nantes', 'Rennes', 'Bordeaux', 'Toulouse', 'Strasbourg', 'Grenoble'];
const PET_NAMES = ['Rex', 'Milo', 'Luna', 'Oscar', 'Nala', 'Simba', 'Kiwi', 'Pixel', 'Moka', 'Figaro'];
const REASONS = ['Vaccination', 'Annual check-up', 'Limping', 'Dental care', 'Skin allergy'];

function pick(list) {
  return list[Math.floor(Math.random() * list.length)];
}

function randomDigits(count) {
  let digits = '';
  for (let i = 0; i < count; i++) {
    digits += Math.floor(Math.random() * 10);
  }
  return digits;
}

// yyyy-MM-dd, the format of the API, `daysAgo` days before today
function isoDate(daysAgo) {
  return new Date(Date.now() - daysAgo * 86400000).toISOString().slice(0, 10);
}

function getJson(path, name) {
  const res = http.get(`${BASE_URL}${path}`, { tags: { name } });
  check(res, { [`${name} is 200`]: (r) => r.status === 200 });
  return res.status === 200 ? res.json() : null;
}

function postJson(path, body, name) {
  const res = http.post(`${BASE_URL}${path}`, JSON.stringify(body), Object.assign({ tags: { name } }, JSON_PARAMS));
  check(res, { [`${name} is 201`]: (r) => r.status === 201 });
  return res.status === 201 ? res.json() : null;
}

// The owners known by this VU (each VU has its own copy of the module): those read by
// setup() before the test, then those it reads or creates.
const knownOwnerIds = [];

// Share of the sessions that read the whole list of owners. It is not paginated: it
// returns every owner with their pets, and grows with each registration (4,209 owners
// after a few soaks: 977 KB, 2 to 5 s without load). Read too often, it becomes the
// bottleneck and hides the effect of the faults. A receptionist opens it now and then,
// and otherwise goes straight to an owner.
const OWNER_LIST_RATIO = parseFloat(__ENV.OWNER_LIST_RATIO || '0.01');

// Reads the list once, before the test: to be returned by the setup() of the scenarios,
// whose result k6 gives to every VU. Without it, each new VU read the whole list on its
// first session; with an arrival rate, slow answers start new VUs, which read the list
// again: a feedback loop that degraded the test on its own.
export function ownersForSetup() {
  const owners = getJson('/api/customer/owners', 'GET /api/customer/owners');
  return { ownerIds: owners ? owners.map((o) => o.id) : [] };
}

// Read-only journey of a receptionist: the vets, sometimes the list of owners, then one
// owner with the pets and visits aggregated by the gateway (customers-service +
// visits-service). `data` is the result of setup().
export function browse(data) {
  group('browse', () => {
    if (knownOwnerIds.length === 0 && data && data.ownerIds) {
      knownOwnerIds.push(...data.ownerIds);
    }
    getJson('/api/vet/vets', 'GET /api/vet/vets');
    if (knownOwnerIds.length === 0 || Math.random() < OWNER_LIST_RATIO) {
      const owners = getJson('/api/customer/owners', 'GET /api/customer/owners');
      if (owners) {
        knownOwnerIds.splice(0, knownOwnerIds.length, ...owners.map((o) => o.id));
      }
    }
    if (knownOwnerIds.length > 0) {
      const id = pick(knownOwnerIds);
      getJson(`/api/customer/owners/${id}`, 'GET /api/customer/owners/{id}');
      getJson(`/api/gateway/owners/${id}`, 'GET /api/gateway/owners/{id}');
    }
  });
}

// Writing journey: a new owner, a pet, a visit, then the details of the owner, which must
// show the visit. The data are generated: no ID is hard-coded.
export function register() {
  group('register', () => {
    const petTypes = getJson('/api/customer/petTypes', 'GET /api/customer/petTypes');
    const owner = postJson('/api/customer/owners', {
      firstName: pick(FIRST_NAMES),
      lastName: `${pick(LAST_NAMES)}-${randomDigits(4)}`,
      address: `${1 + Math.floor(Math.random() * 200)} rue de la Paix`,
      city: pick(CITIES),
      telephone: `06${randomDigits(8)}`,
    }, 'POST /api/customer/owners');
    if (!owner || !petTypes || petTypes.length === 0) {
      return;
    }
    knownOwnerIds.push(owner.id);

    const pet = postJson(`/api/customer/owners/${owner.id}/pets`, {
      name: pick(PET_NAMES),
      birthDate: isoDate(365 + Math.floor(Math.random() * 3000)),
      typeId: pick(petTypes).id,
    }, 'POST /api/customer/owners/{id}/pets');
    if (!pet) {
      return;
    }

    postJson(`/api/visit/owners/${owner.id}/pets/${pet.id}/visits`, {
      date: isoDate(0),
      description: pick(REASONS),
    }, 'POST /api/visit/owners/{id}/pets/{id}/visits');

    const details = getJson(`/api/gateway/owners/${owner.id}`, 'GET /api/gateway/owners/{id}');
    // Empty when the circuit breaker of the gateway answered instead of visits-service
    check(details, {
      'the new visit is in the owner details': (d) =>
        d !== null && d.pets.some((p) => p.id === pet.id && p.visits.length > 0),
    });
  });
}

// A user session: mostly reads, sometimes a registration, with a think time.
export function session(data) {
  if (Math.random() < 0.2) {
    register();
  } else {
    browse(data);
  }
  sleep(0.5 + Math.random());
}

// The thresholds of the scenarios: failed checks and requests, and latency per route
// group. They make the test fail (exit code 99) when they are not met.
export function thresholds(p95Ms, maxErrorRate) {
  return {
    http_req_failed: [`rate<${maxErrorRate}`],
    http_req_duration: [`p(95)<${p95Ms}`],
    checks: [`rate>${1 - maxErrorRate}`],
  };
}
