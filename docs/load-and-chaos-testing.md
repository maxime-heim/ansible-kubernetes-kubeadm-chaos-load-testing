# Tests de charge et chaos testing sur PetClinic

Ce guide explique comment ce dépôt teste la tenue de Spring PetClinic sous charge et face aux pannes, comment **lire les métriques pendant un test**, et ce que les tests ont réellement donné, **résultat attendu contre résultat mesuré**. Toutes les mesures et figures viennent du cluster décrit dans le [README](../README.md) (3 workers de 2 CPU), le 30/11/2026.

L'installation et les commandes sont décrites dans la section [Load & chaos testing du README](../README.md#load--chaos-testing). Ce guide part du principe que PetClinic, k6-operator et Chaos Mesh sont déployés.

## Sommaire

1. [Les notions en cinq minutes](#1-les-notions-en-cinq-minutes)
2. [Le chemin des métriques](#2-le-chemin-des-métriques)
3. [Lire le dashboard pendant un test](#3-lire-le-dashboard-pendant-un-test)
4. [Une démo minute par minute](#4-une-démo-minute-par-minute)
5. [Résultats des tests de charge](#5-résultats-des-tests-de-charge)
6. [Résultats des expériences de chaos](#6-résultats-des-expériences-de-chaos)
7. [Ce que la mise au point a appris](#7-ce-que-la-mise-au-point-a-appris)
8. [Refaire les mesures et les figures](#8-refaire-les-mesures-et-les-figures)

---

## 1. Les notions en cinq minutes

### Test de charge

Un test de charge simule des utilisateurs, et mesure le temps de réponse et les erreurs. Chaque scénario pose une question différente :

| Scénario | Question posée | Forme de la charge |
|----------|----------------|--------------------|
| `smoke` | Est-ce que tout répond ? | 2 utilisateurs, 1 minute |
| `load` | Le service tient-il la charge prévue ? | Paliers croissants, tenus quelques minutes |
| `stress` | Où est la limite, et comment casse-t-il ? | Débit croissant, jusqu'à la dégradation |
| `soak` | Tient-il dans la durée ? | Débit modéré et constant, longtemps |

Deux façons de générer la charge :

- **Un nombre d'utilisateurs virtuels (VUs)** (`smoke`, `load`). Chaque VU attend la réponse avant de recommencer : si le service ralentit, la charge baisse d'elle-même. C'est réaliste pour des humains, mais cela masque une partie de la dégradation.
- **Un débit d'arrivée** (`stress`, `soak`) : k6 démarre N sessions par seconde, quoi qu'il arrive. Si le service ralentit, k6 lance plus de VUs pour tenir le débit, et la file s'allonge. Une saturation se voit donc franchement.

Chaque scénario a des **seuils** (`thresholds`), par exemple un p95 sous 800 ms et moins de 1 % d'erreurs. Le test se termine par un verdict, `PASS` ou `FAIL`, et pas seulement par des courbes.

### Chaos engineering

Le chaos engineering consiste à **injecter une panne volontairement, sous charge**, pour vérifier une hypothèse sur le comportement du système. Une expérience suit toujours cette démarche :

1. **Définir l'état stable**, mesurable : ici, 27 requêtes/s, 0 erreur, 10 à 50 ms de latence moyenne.
2. **Écrire une hypothèse** : « si un des deux pods de customers meurt, le second prend le relais avec moins de 1 % d'erreurs ».
3. **Injecter la panne**, en limitant le **rayon d'impact** : un seul namespace (`petclinic`), une durée bornée.
4. **Observer** les métriques pendant et après la panne.
5. **Conclure** : l'hypothèse est confirmée ou réfutée. Une hypothèse réfutée n'est pas un échec du test, c'est une faiblesse trouvée avant la production.

La charge et le chaos vont ensemble : une panne injectée sans trafic ne montre presque rien. Toutes les expériences ci-dessous ont tourné sous un `soak` de 8 sessions/s.

---

## 2. Le chemin des métriques

```mermaid
flowchart LR
  k6[k6 runner] -- "remote write<br/>k6_http_reqs_total, k6_vus..." --> prom[(Prometheus)]
  subgraph petclinic[Namespace petclinic]
    gw[api-gateway]
    svc[customers / visits / vets]
  end
  gw -- "spring_cloud_gateway_requests<br/>resilience4j_circuitbreaker_state" --> pm[PodMonitor petclinic]
  svc -- "http_server_requests<br/>hikaricp_connections" --> pm
  pm --> prom
  ksm[kube-state-metrics<br/>node-exporter] -- "pods disponibles, CPU" --> prom
  cm[chaos-controller-manager] -- "chaos_controller_manager_*" --> prom
  prom --> graf[Grafana]
```

| Métrique | Source | Ce qu'elle dit |
|----------|--------|----------------|
| `k6_http_reqs_total{expected_response}` | k6 | Requêtes envoyées, et celles en erreur, **vues par l'utilisateur** |
| `k6_vus` | k6 | Nombre d'utilisateurs virtuels actifs : il monte quand le service ralentit, avec un débit d'arrivée |
| `spring_cloud_gateway_requests_seconds` | api-gateway | Durée et statut de chaque requête, **par route** (`routeId`), à l'entrée du système |
| `http_server_requests_seconds` | chaque service | Durée et statut côté serveur, par URI |
| `hikaricp_connections_active` / `_pending` | customers, visits, vets | Connexions MySQL utilisées, et requêtes **en attente** d'une connexion |
| `resilience4j_circuitbreaker_state` | api-gateway | État du circuit breaker : fermé, semi-ouvert, ouvert |
| `kube_deployment_status_replicas_available` | kube-state-metrics | Pods prêts par Deployment |
| `container_cpu_usage_seconds_total`, `node_cpu_seconds_total` | kubelet, node-exporter | CPU par pod et par nœud |
| `chaos_controller_manager_chaos_experiments`, `..._emitted_event_total` | Chaos Mesh | Expériences en cours, et instants d'injection |

> **Le p95 de k6 dans Prometheus est cumulé.** La sortie remote write de k6 calcule ses percentiles (`k6_http_req_duration_p95`) **depuis le début du test**. Une minute lente y reste visible jusqu'à la fin, et la récupération après une panne ne se voit jamais. Pour suivre la latence dans le temps, ce dépôt utilise donc la mesure de la gateway, calculée par intervalle. Le p95 de k6 reste fiable dans le résumé de fin de test.

---

## 3. Lire le dashboard pendant un test

Ouvrir Grafana (https://grafana.homelab.local), puis **Dashboards → « PetClinic - load & chaos »**. Choisir le test dans la variable **Test** : son `testid` est affiché par `make load-run` ou `make demo`. Les panneaux se lisent de haut en bas, du symptôme vers la cause.

### Les repères de chaos

- **Bande rouge** : une expérience avec une durée est en cours (réseau, stress CPU, Workflow).
- **Marque orange** : Chaos Mesh vient d'appliquer une panne. C'est le seul repère d'une panne instantanée comme un pod-kill.

Ces repères apparaissent sur **tous** les panneaux : on voit d'un coup d'œil ce qui change au moment de l'injection.

### Rangée « Load sent by k6, latency at the gateway » : le symptôme

| Panneau | État sain mesuré | Signe de problème |
|---------|------------------|-------------------|
| **Virtual users and requests per second** | ~27 req/s à 8 sessions/s, 10 à 20 VUs | Les VUs grimpent (jusqu'à 100) : les réponses ralentissent, k6 lance des VUs pour tenir le débit. Les req/s chutent : les VUs sont bloqués. |
| **Error rate seen by k6** | 0 % | Toute valeur au-dessus de 1 % fait échouer le seuil des scénarios |
| **Mean latency per route, at the gateway** | customers 30 à 70 ms, vets ~11 ms, visits ~16 ms, détail propriétaire ~10 ms | Échelle à surveiller : 10 s est le délai d'attente de la gateway, 30 s celui du pool de connexions. Les courbes en pointillés donnent le maximum. |

### Rangée « PetClinic: what the services see » : où ça se passe

| Panneau | Ce qu'il apprend |
|---------|------------------|
| **Requests per second per service** | Quel service reçoit le trafic. Une chute isolée désigne le service touché. |
| **5xx per second, at the gateway and per service** | **Qui** répond l'erreur. Un 503 de la gateway en quelques ms signifie qu'elle n'a pas appelé le service : soit elle n'en a trouvé aucune instance, soit le `defaultCircuitBreaker` est ouvert (voir « Mechanisms »). Un 500 côté service vient du code ou de la base. |
| **Available pods per deployment** | Un pod-kill se voit comme un creux, jusqu'à ce que le nouveau pod soit prêt (une JVM met environ une minute). |
| **CPU per pod** | Qui consomme. Les JVM n'ont pas de limite CPU : un pod peut prendre tout le nœud. |

### Rangée « Mechanisms: why it slows down or fails » : la cause

| Panneau | Ce qu'il apprend |
|---------|------------------|
| **Database connection pools (Hikari)** | Chaque pod a 10 connexions MySQL. Quand elles sont toutes prises, les requêtes **attendent**, jusqu'à 30 s, puis échouent. Une base lente se voit ici avant tout le reste. |
| **Circuit breakers of the gateway** | 0 fermé, 1 semi-ouvert, 2 ouvert. Ouvert, le circuit breaker répond tout de suite avec une valeur de repli, au lieu d'attendre le service en panne. Il y en a deux : `getOwnerDetails`, qui protège le détail propriétaire, et `defaultCircuitBreaker`, **partagé par toutes les routes** : ouvert, il fait répondre 503 à toutes les routes. |

### Rangée « Chaos: what Chaos Mesh injects »

**Experiments in progress** : les expériences actives, par type. Le dashboard de Chaos Mesh (https://chaos-mesh.homelab.local, jeton : `make chaos-token`) donne leur détail, leurs événements et leurs cibles.

### Les autres dashboards

- **« k6 Prometheus »**, le dashboard officiel de k6 : le détail par requête. Attention, ses percentiles sont cumulés (voir plus haut).
- **« Spring Petclinic Metrics »** : les métriques métier, propriétaires et visites créés.

---

## 4. Une démo minute par minute

```bash
make demo EXPERIMENT=network-partition-gateway-visits
```

| Temps | Ce qui se passe | Ce qu'il faut regarder |
|-------|-----------------|------------------------|
| 0:00 | k6 démarre un soak à 8 sessions/s. `setup()` lit une fois la liste des propriétaires. | Les req/s montent à ~27, le taux d'erreur reste à 0. |
| 0:00 → 2:00 | État stable | Les latences par route sont plates : c'est la référence. |
| 2:00 | `make chaos-run` crée l'expérience, et une bande rouge apparaît. | La latence de visits-service monte à 10 s, et celle du détail propriétaire à plusieurs secondes. Les créations de visites échouent. |
| ~2:40 | Le circuit breaker `getOwnerDetails` passe à « open » (rangée « Mechanisms »). | Le détail propriétaire **redescend** à quelques ms, car le circuit breaker répond sans attendre. Seule la création de visites échoue encore. |
| 4:00 | Chaos Mesh retire la partition. | Le circuit breaker passe à « half open », puis « closed » dans la minute qui suit. |
| 4:00 → 8:00 | Récupération | Retour aux valeurs de l'état stable : c'est le critère d'une bonne récupération. |
| 8:00 | Fin du soak | Le terminal affiche le résumé de k6 et `PASS` ou `FAIL`. |

Dans un terminal à côté, `kubectl -n petclinic get pods -w` montre les pods tués et recréés, et `make chaos-list` les expériences en cours.

---

## 5. Résultats des tests de charge

Les quatre scénarios ont tourné sur le cluster, sans panne injectée. La question : où se situe la charge nominale par rapport à la limite ?

| Scénario | Attendu | Mesuré | Verdict |
|----------|---------|--------|---------|
| `smoke` | Tous les parcours répondent, p95 < 1 s | 920 checks sur 920, 0 erreur, p95 28 ms | **PASS** |
| `load` | Paliers de 5, 10 et 15 VUs tenus : p95 < 800 ms, < 1 % d'erreurs | 0 erreur sur 21 640 requêtes, p95 25 ms, jusqu'à 47 req/s | **PASS** |
| `stress` | Une dégradation quelque part entre 5 et 60 sessions/s : les seuils doivent échouer, l'intérêt est de voir **où** et **comment** | Aucune erreur jusqu'à ~150 req/s (~45 sessions/s), puis 19 % d'erreurs | **FAIL attendu** |
| `soak` | Stable à 8 sessions/s | ~27 req/s, 0 erreur, latence moyenne de 10 à 50 ms par route : c'est l'état stable des expériences | **PASS** dans les fenêtres sans panne |

### 5.1 `load` : une large marge

![load](images/load.png)

**Ce qu'on voit.**
- Chaque palier fait monter le débit (16, 31, puis 47 req/s), et **la latence ne bouge pas** : vets et visits restent autour de 10 à 20 ms, customers oscille entre 10 et 130 ms.
- Les workers ne dépassent pas 1,2 cœur sur 2.

**Lecture.** Une latence plate alors que la charge augmente signifie que le système est loin de sa limite. La charge nominale de ce scénario (15 utilisateurs) ne sollicite PetClinic qu'à environ un tiers de ce que montre le `stress`.

### 5.2 `stress` : comment PetClinic casse

![stress](images/stress.png)

**Ce qu'on voit, de haut en bas.**
- **Jusqu'à 19:32, environ 150 req/s** (45 sessions/s, 5,5 fois l'état stable) : aucune erreur. Le nombre de VUs monte régulièrement, comme le débit.
- **À 19:32** :
  - le worker 192.168.1.231 (`k8s-worker-01`), qui héberge MySQL, atteint **2 cœurs sur 2** ;
  - jusqu'à 35 requêtes attendent une connexion MySQL (panneau Hikari) ;
  - le **`defaultCircuitBreaker`** d'un pod de la gateway s'ouvre (avant-dernier panneau).
- **Aussitôt, les erreurs passent de 0 à plus de 100/s**, et la latence des routes relayées **tombe sous 1 ms**. Ce n'est pas une amélioration : le circuit breaker répond tout de suite par son repli, un 503.
- Le cycle recommence quand le débit atteint 60 sessions/s.

**Le résultat le plus instructif : un p95 de 180 ms seulement, avec 19 % d'erreurs.** Des échecs rapides tirent le p95 vers le bas. Un p95 bas ne veut pas dire que le service va bien : il faut toujours le lire **avec** le taux d'erreur.

**Pourquoi toutes les routes à la fois ?** La gateway applique à **toutes ses routes** un circuit breaker par défaut, `defaultCircuitBreaker`, défini dans `spring-petclinic-api-gateway/src/main/resources/application.yml`. C'est **un seul** circuit breaker, partagé par toutes les routes. Quand customers ralentit et échoue, il s'ouvre, et la gateway refuse aussi vets et visits, qui fonctionnaient : 14 047 appels refusés pendant le test, pour 13 623 erreurs. Seul le détail propriétaire continue de répondre, parce qu'il passe par son propre circuit breaker, `getOwnerDetails`.

**Effet de bord sur la plateforme.** Les JVM n'ont pas de limite CPU. Quand `k8s-worker-01` a saturé, des composants d'infrastructure du même nœud ont échoué leurs sondes : le conteneur `frr` de MetalLB a été redémarré, et les sondes de Longhorn et du Prometheus Operator ont expiré. node-exporter n'a pas pu être collecté pendant un moment, d'où le trait droit sur la courbe CPU de ce worker. La surcharge d'une application a débordé sur l'infrastructure du nœud.

**Leçon.** La limite de PetClinic sur ce cluster est **le nœud de MySQL**, et le circuit breaker partagé transforme la saturation d'un service en panne de toute la gateway. Les pistes sont un circuit breaker par route, des limites CPU pour protéger les composants du nœud, et MySQL sur un nœud dédié.

---

## 6. Résultats des expériences de chaos

Toutes les expériences ont tourné sous un `soak` de 8 sessions/s, avec l'état stable de la section 1. Sur chaque figure : en haut, ce que voit k6 ; au milieu, la latence moyenne par route à la gateway, en **échelle logarithmique** ; en bas, la métrique qui explique la panne. Les bandes rouges marquent la panne, les bandes grises les pauses, et les traits pointillés les événements.

### 6.1 Kill d'un pod de customers-service

| | |
|---|---|
| **Panne** | `pod-kill-customers` : un des 2 pods de customers-service est tué, sans délai de grâce |
| **Hypothèse** | Le second pod prend le relais, avec moins de 1 % d'erreurs |
| **On s'attend à voir** | Un creux dans « Available pods », quasiment rien ailleurs |
| **Verdict** | **Réfutée de peu** : 1,1 % d'erreurs (144 sur 12 980), seuil de 1 % non tenu |

![pod-kill-customers](images/pod-kill-customers.png)

**Ce qu'on voit.**
- Pendant environ 1 min 20 après le kill, les erreurs montent jusqu'à 3,5/s et les requêtes chutent de 27 à 16/s.
- La latence de customers grimpe à ~4 s, et celle du détail propriétaire à ~6 s.
- Le nouveau pod est prêt environ une minute après le kill.
- Eureka ne retire le pod mort que **2 min 21 s** après le kill (trait de droite).

**Pourquoi.** La gateway choisit ses instances dans le registre d'Eureka, pas dans les Services Kubernetes. Un pod tué brutalement ne se désinscrit pas : Eureka attend l'expiration de son bail (90 s), puis le passage suivant de sa tâche d'éviction (toutes les 60 s). D'ici là, une partie des requêtes part vers une IP morte. Les erreurs cessent avant le retrait officiel, une fois le nouveau pod inscrit et les caches rafraîchis, mais les métriques ne permettent pas de dire précisément quel mécanisme les arrête.

**Leçon.** Deux réplicas ne suffisent pas si la découverte de services est lente à oublier un pod. Les pistes sont un bail Eureka plus court, une nouvelle tentative de la gateway vers l'autre instance (filtre `Retry`), ou la découverte par les Services Kubernetes.

### 6.2 Kill du seul pod d'Eureka

| | |
|---|---|
| **Panne** | `pod-kill-discovery-server` : le seul pod de discovery-server (Eureka) est tué |
| **Hypothèse** | Les clients gardent leur copie du registre : aucune erreur pendant le redémarrage |
| **On s'attend à voir** | discovery-server à 0 pod pendant ~30 s, aucune erreur |
| **Verdict** | **Confirmée pendant la panne, réfutée au redémarrage** : 101 erreurs (1,9 % de la fenêtre) |

![pod-kill-discovery-server](images/pod-kill-discovery-server.png)

**Ce qu'on voit.**
- Pendant qu'Eureka est arrêté, **aucune erreur** : l'hypothèse tient.
- Les erreurs (des 503 sur `/api/vet/vets` et sur la création de visites) n'arrivent qu'**une quarantaine de secondes après** la réinscription des services, puis disparaissent en 30 s.

**Pourquoi.** Le nouvel Eureka démarre avec un registre **vide**. Les services s'y réinscrivent l'un après l'autre. La gateway, elle, rafraîchit sa copie toutes les 30 s : elle a récupéré un registre où il manquait encore des services, et a répondu 503 (« aucune instance ») pour ceux-là, jusqu'au rafraîchissement suivant.

**Leçon.** Le cache protège de la panne d'Eureka, mais le redémarrage d'un registre vide est dangereux. Un Eureka répliqué, dont les pairs se partagent le registre, éviterait ce trou.

### 6.3 Partition entre la gateway et visits-service

| | |
|---|---|
| **Panne** | `network-partition-gateway-visits` : coupure réseau entre api-gateway et visits-service, 2 min |
| **Hypothèse** | `/api/visit/**` échoue, mais le détail propriétaire reste en 200 grâce au circuit breaker (visites vides) |
| **On s'attend à voir** | Des erreurs sur la création de visites uniquement, et le circuit breaker ouvert |
| **Verdict** | **Confirmée**, avec un coût en latence |

![network-partition-gateway-visits](images/network-partition-gateway-visits.png)

**Ce qu'on voit.**
- **163 erreurs, toutes sur `POST /api/visit/...`**. Aucune autre route n'échoue.
- La route de visits-service plafonne à 10 s, le délai d'attente de la gateway.
- Le détail propriétaire monte d'abord à ~7 s : il attend visits-service, puis répond avec des visites vides.
- Dès que le circuit breaker **s'ouvre** (environ 40 s après le début de la panne), le détail propriétaire **retombe à quelques ms**, car la valeur de repli est immédiate.
- Le circuit breaker passe en « half open », laisse passer quelques appels de test (petit pic de latence), puis se referme une fois la partition levée.

**Leçon.** Le circuit breaker fait exactement son travail : il transforme une panne en dégradation, et évite d'attendre un service mort. Son coût est la période avant son ouverture, pendant laquelle chaque requête paie le délai d'attente. Les deux pods de la gateway ont chacun leur circuit breaker, qui s'ouvrent et se ferment indépendamment.

### 6.4 MySQL lent

| | |
|---|---|
| **Panne** | `network-delay-mysql` : +200 ms (±50 ms) sur chaque paquet envoyé par MySQL. Ici, l'étape de 2 min du Workflow. |
| **Hypothèse** | La latence augmente, sans erreur, et `/api/vet/vets` ne change pas, car il est en cache |
| **On s'attend à voir** | Les latences des routes qui lisent la base augmentent de quelques centaines de ms |
| **Verdict** | **Réfutée** : 28 % d'erreurs, et le cache supposé n'existe pas |

![network-delay-mysql](images/network-delay-mysql.png)

**Ce qu'on voit.**
- Les erreurs montent progressivement jusqu'à 11/s, et continuent environ 45 s après la fin de la panne.
- La latence de customers passe de ~35 ms à ~3 s, et le détail propriétaire à ~5 s.
- **vets et visits ralentissent aussi**, jusqu'à 2 s et 1 s, alors que `/vets` devait être en cache. Côté serveur, vets-service mesure lui-même 2,5 s : il interroge donc bien MySQL.
- En bas, le pool de customers est saturé : 20 connexions utilisées sur 20, et **jusqu'à 67 requêtes en attente**.
- Le `defaultCircuitBreaker` d'un des deux pods de la gateway s'ouvre à 18:25, et se referme à 18:26.
- Tout revient à la normale quand il se referme.

**Pourquoi.** Chaque requête fait plusieurs allers-retours avec MySQL, donc 200 ms par paquet coûtent bien plus que 200 ms par requête. Les connexions restent occupées plus longtemps, le pool de 10 connexions par pod s'épuise, et les requêtes s'empilent jusqu'au délai de 30 s de Hikari. vets ralentit parce que **son cache n'est pas actif** : `CacheConfig` ne s'applique qu'avec le profil Spring `production`, et le chart démarre les services avec `SPRING_PROFILES_ACTIVE=docker,mysql`, qui remplace le profil `production` de leur `application.yml`. `@Cacheable` n'a alors aucun effet. Une partie des erreurs sont aussi des **503 en 1 ms** de la gateway, y compris sur vets. C'est le **`defaultCircuitBreaker`**, partagé par toutes les routes. Les échecs de customers l'ont ouvert sur un pod de la gateway (panneau du bas), et il a refusé 651 appels, toutes routes confondues. Il reste ouvert une minute, **après** la fin de la panne : c'est lui qui retarde le retour à la normale, pas MySQL.

**Leçon.** Une base lente fait bien plus de dégâts qu'un CPU saturé (voir 6.5). Le panneau Hikari est le premier à le montrer. Des délais d'attente plus courts côté services et un pool dimensionné pour la charge limiteraient l'effet boule de neige, et un circuit breaker par route éviterait de contaminer vets et visits.

### 6.5 Stress CPU sur customers-service

| | |
|---|---|
| **Panne** | `stress-cpu-customers` : 2 workers stress-ng à 100 % dans chaque pod de customers-service, 3 min |
| **Hypothèse** | La latence de customers augmente nettement, et les voisins ralentissent (pas de limite CPU) |
| **On s'attend à voir** | Le CPU des pods et des nœuds à 100 %, et la latence de customers en hausse |
| **Verdict** | **Réfutée** : quasiment aucun effet |

![stress-cpu-customers](images/stress-cpu-customers.png)

**Ce qu'on voit.**
- Le stress prend bien effet : les pods de customers montent à 1,3 et 1,7 cœur, et deux workers sont à 2 cœurs sur 2.
- Pourtant, la latence de customers reste dans son bruit habituel (30 à 140 ms), et il n'y a **aucune erreur**.

**Pourquoi.** À 27 req/s, les requêtes de PetClinic sont courtes, et l'ordonnanceur Linux partage le CPU entre les processus : la JVM obtient encore assez de temps CPU pour les servir.

**Leçon.** Un CPU à 100 % n'est pas forcément un problème : c'est la latence qui compte. Cette expérience montre aussi l'intérêt de **mesurer** : l'intuition (« CPU saturé, donc service lent ») était fausse.

### 6.6 Workflow : plusieurs pannes enchaînées

| | |
|---|---|
| **Panne** | `workflow-cascade` : kill d'un pod customers, pause de 90 s, MySQL lent 2 min, pause de 90 s, stress CPU 2 min |
| **Hypothèse** | Chaque panne a son effet, et le système revient à l'état stable pendant les pauses |
| **On s'attend à voir** | Des bandes rouges avec un effet, des bandes grises calmes |
| **Verdict** | **Partiellement confirmée** : les effets sont ceux des expériences seules, mais les pauses sont trop courtes |

![workflow-cascade](images/workflow-cascade.png)

**Ce qu'on voit.**
- Les étapes s'enchaînent aux horaires prévus, avec les effets des expériences isolées : 12 % d'erreurs au kill, 28 % avec MySQL lent, 0 % avec le stress CPU.
- Les **pauses ne sont pas calmes** : 7 % d'erreurs pendant chacune. Eureka ne retire le pod tué que 2 min 15 s après le kill, donc au début de l'étape suivante. Et le `defaultCircuitBreaker`, ouvert pendant la lenteur de MySQL, reste ouvert une minute après sa fin.
- Après le Workflow : 0 erreur sur 11 757 requêtes.

**Leçon.** Le temps de récupération fait partie du résultat. Ici, il dépasse 90 s, ce qui limite la fréquence de pannes que PetClinic peut absorber. Un Workflow sert aussi à mesurer ce temps.

### Synthèse

| Expérience | Hypothèse | Verdict | Mécanisme en cause |
|------------|-----------|---------|--------------------|
| Kill d'un pod customers | < 1 % d'erreurs | Réfutée (1,1 %) | Eureka retire le pod mort après 2 min 21 s |
| Kill d'Eureka | Aucune erreur | Réfutée au redémarrage | Registre vide au redémarrage |
| Partition gateway ↔ visits | Dégradé, pas en panne | Confirmée | Circuit breaker |
| MySQL lent | Plus lent, sans erreur | Réfutée (28 %) | Pool de connexions épuisé, puis circuit breaker partagé ouvert |
| Stress CPU | Plus lent | Réfutée (aucun effet) | Le CPU suffit encore |
| Workflow | Récupération pendant les pauses | Partielle | Récupération plus longue que 90 s (Eureka, circuit breaker) |
| `stress` (section 5.2) | Casser quelque part | Casse vers 45 sessions/s | CPU du nœud de MySQL, puis circuit breaker partagé |

Le point faible principal de PetClinic n'est ni le CPU de ses services ni le nombre de réplicas. Ce sont **la découverte de services** (Eureka et ses caches), **l'accès à la base**, et **le circuit breaker par défaut de la gateway**, partagé par toutes les routes, qui étend la panne d'un service à tous les autres.

---

## 7. Ce que la mise au point a appris

Plusieurs problèmes sont apparus en validant ces tests sur le cluster. Ils sont aussi instructifs que les résultats.

1. **Le générateur de charge peut créer sa propre panne.** La première version des parcours lisait la liste complète des propriétaires à chaque session. Cette liste n'est pas paginée et grossit à chaque test : 4 209 propriétaires, soit 977 Ko et 2 à 5 s sans charge. Avec un débit d'arrivée, les réponses lentes faisaient démarrer de nouveaux VUs, qui relisaient la liste. Le soak est monté de 9 à 60 VUs en une minute, et a échoué avec 81 % d'erreurs **avant toute panne**. Aujourd'hui, la liste est lue une fois par `setup()`, puis dans 1 % des sessions. **Toujours vérifier l'état stable avant d'interpréter une panne.**
2. **Un percentile cumulé cache la récupération** : voir l'encadré de la section 2.
3. **Un label peut être écrasé à la collecte.** Les métriques de Chaos Mesh portent un label `namespace` (celui de l'expérience) que Prometheus remplaçait par celui du contrôleur. Les annotations de chaos restaient vides. C'est corrigé avec `honorLabels: true` dans le PodMonitor.
4. **Une panne instantanée n'a pas de durée.** Un pod-kill passe directement en phase `finished` et n'apparaît jamais comme une bande. D'où la marque orange, tirée des événements `Applied`.
5. **L'infrastructure a ses prérequis.** MySQL 8.4 exige un CPU x86-64-v2 : le type `qemu64` de Proxmox le faisait planter (`Fatal glibc error`). Terraform fixe désormais le type `x86-64-v2-AES`.
6. **Toutes les pannes ne sont pas injectables.** JVMChaos doit écrire l'agent Byteman dans le conteneur, or le chart impose un système de fichiers en lecture seule. L'expérience a été retirée plutôt que d'affaiblir la sécurité du chart.
7. **Une hypothèse peut reposer sur une configuration supposée.** L'hypothèse du délai MySQL comptait sur le cache de `/vets`, lu dans le code (`@Cacheable`). La mesure côté serveur (2,5 s sur `/vets`) a montré que ce cache n'était pas actif : il dépend d'un profil Spring que le chart remplace. **Ce qu'on lit dans le code n'est pas forcément ce qui tourne.**
8. **Une cause cachée se trouve en croisant les métriques.** Des 503 en 1 ms sur vets, pendant une panne de MySQL, sont restés inexpliqués jusqu'à ce que le `stress` montre la même signature : seules les routes relayées par la gateway échouaient, pas le détail propriétaire. La configuration de la gateway a alors révélé le `defaultCircuitBreaker` partagé, et sa métrique `resilience4j_circuitbreaker_not_permitted_calls_total` l'a confirmé. **Une hypothèse sur une cause se vérifie par une métrique, pas par l'intuition.**
9. **Le réseau du cluster conditionne NetworkChaos.** Avec kube-proxy, le trafic vers un Service quitte le pod avec l'IP du Service : un filtre sur l'IP du pod destinataire ne le voit pas. Le délai MySQL est donc injecté côté MySQL (voir le README, « NetworkChaos et Cilium »).

---

## 8. Refaire les mesures et les figures

```bash
make demo EXPERIMENT=pod-kill-customers      # une expérience sous charge, avec verdict
make load-run SCENARIO=load                  # un scénario de charge seul
```

Les figures de ce guide sont tracées à partir de Prometheus par [`docs/scripts/plot_results.py`](scripts/plot_results.py). Prometheus conserve 10 jours de métriques. Pour tracer un nouveau test, il faut modifier les identifiants de test et les heures UTC dans le script : `make load-run` affiche le `testid`, et `make demo` l'heure d'injection.

```bash
pip install matplotlib
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090 &
python3 docs/scripts/plot_results.py                       # toutes les figures
python3 docs/scripts/plot_results.py pod-kill-customers    # une seule
```
