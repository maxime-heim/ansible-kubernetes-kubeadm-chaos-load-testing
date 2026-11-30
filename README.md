# kubernetes-on-proxmox

Cluster Kubernetes homelab déployé sur Proxmox via Terraform et Ansible. Aucune exposition internet — certificats TLS signés par une CA privée locale.

## Stack

| Couche | Outil | Rôle |
|--------|-------|------|
| Hyperviseur | Proxmox VE | Hébergement des VMs |
| OS VMs | Debian 13 (Trixie) | Image cloud + qemu-guest-agent |
| Infra | Terraform + bpg/proxmox | Création des VMs |
| Configuration | Ansible | Installation et configuration du cluster |
| Kubernetes | kubeadm 1.35 | Bootstrap du cluster |
| CNI | Cilium + Hubble | Réseau pods + observabilité |
| Ingress | Traefik | Reverse proxy (DaemonSet, hostPort 80/443) |
| LoadBalancer | MetalLB | IP flottante pour Traefik (L2) |
| Stockage | Longhorn | CSI — volumes persistants distribués |
| TLS | cert-manager + CA privée | Certificats valides sur le réseau local |
| GitOps | ArgoCD | Synchronisation des apps depuis ce repo |
| Monitoring | Prometheus + Grafana | Métriques cluster, de PetClinic et des tests de charge |
| Application de test | Spring PetClinic Microservices | Cible des tests (chart Helm, MySQL, 2 pods par service) |
| Test de charge | k6 + k6-operator | Scénarios en JavaScript lancés dans le cluster (`TestRun`) |
| Chaos testing | Chaos Mesh | Pannes injectées dans PetClinic : pods, réseau, CPU |

## Topologie

```
Nœud Proxmox   VM              Rôle            CPU   RAM     Disque
pve1           k8s-cp-01       control-plane    3     7 GB    20 GB
pve2           k8s-cp-02       control-plane    3     7 GB    20 GB
pve3           k8s-cp-03       control-plane    3     7 GB    20 GB
pve1           k8s-worker-01   worker           2     6 GB    20 GB
pve2           k8s-worker-02   worker           2     6 GB    20 GB
pve3           k8s-worker-03   worker           2     6 GB    20 GB
```

- IPs des nœuds : control planes `192.168.1.221-223`, workers `192.168.1.231-233` (statiques, configurables dans `terraform/variables.tf`)
- VIP de l'API Kubernetes : `192.168.1.220` (kube-vip, configurable dans `ansible/group_vars/all.yml`)
- Réseau pods : `10.244.0.0/16` (Cilium)
- IP LoadBalancer Traefik : `192.168.1.200` (MetalLB, configurable dans `gitops/metallb/manifests/pool.yaml`)
- Domaine local : `homelab.local` (configurable dans les manifests de `gitops/` et dans `ansible/group_vars/all.yml`)

---

## Prérequis

### 1. Clé SSH

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519
export TF_VAR_ssh_public_key="$(cat ~/.ssh/id_ed25519.pub)"
```

### 2. Token API Proxmox

Depuis l'interface Proxmox : **Datacenter → Permissions → API Tokens → Add**

```
User : root@pam  |  Token : terraform  |  Privilege Separation : décoché
```

```bash
export TF_VAR_proxmox_credentials='root@pam!terraform=<uuid>'
```

### 3. Template Proxmox (une seule fois, sur le shell de pve1)

```bash
apt install -y libguestfs-tools
wget https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2

virt-customize -a debian-13-genericcloud-amd64.qcow2 \
  --install qemu-guest-agent \
  --run-command 'systemctl enable qemu-guest-agent'

qm create 9004 --name debian-13-template --memory 1024 --net0 virtio,bridge=vmbr0 --ostype l26
qm importdisk 9004 debian-13-genericcloud-amd64.qcow2 local-lvm
qm set 9004 --scsihw virtio-scsi-pci --scsi0 local-lvm:vm-9004-disk-0,discard=on
qm set 9004 --ide2 local-lvm:cloudinit
qm set 9004 --boot order=scsi0
qm set 9004 --serial0 socket --vga serial0
qm set 9004 --agent enabled=1
qm template 9004
```

### 4. Outils locaux

- Terraform >= 1.14
- Ansible >= 2.20

```bash
make setup
```

---

## Déploiement

### 1. Terraform — Création des VMs

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
# Remplir proxmox_endpoint, et ssh_public_key
make up
```

Terraform crée les 6 VMs (1 control plane et 1 worker par nœud Proxmox) et génère `ansible/inventory.yml`.

### 2. Ansible — Cluster complet

Le playbook installe dans l'ordre :

| Phase | Rôles |
|-------|-------|
| Nœuds | swap, kernel, storage, containerd, kubernetes_packages |
| Control plane | k8s_control_plane (+ kube_vip), helm, cilium |
| Control planes secondaires | k8s_control_plane_join |
| Workers | k8s_worker |
| Addons | metrics_server, longhorn, metallb, cert_manager, traefik, argocd, monitoring |

En fin de playbook, les URLs et mots de passe d'accès sont affichés.

### 3. Certificat CA — import Windows (une seule fois)

Le playbook génère `ca.crt` à la racine du projet. L'importer dans Windows pour que les certificats `*.homelab.local` soient reconnus comme valides :

```powershell
# PowerShell en Admin
Import-Certificate -FilePath "ca.crt" -CertStoreLocation Cert:\LocalMachine\Root
```

### 4. DNS local

Ajouter dans `C:\Windows\System32\drivers\etc\hosts` (en Admin) :

```
192.168.1.200  argocd.homelab.local grafana.homelab.local hubble.homelab.local traefik.homelab.local petclinic.homelab.local chaos-mesh.homelab.local
```

> Remplacer `192.168.1.200` par la première IP du range MetalLB si modifié.

---

## Accès

| Service | URL |
|---------|-----|
| ArgoCD | https://argocd.homelab.local |
| Grafana | https://grafana.homelab.local |
| Hubble | https://hubble.homelab.local |
| Traefik | https://traefik.homelab.local/dashboard/ |
| PetClinic | https://petclinic.homelab.local |
| Chaos Mesh | https://chaos-mesh.homelab.local (jeton : `make chaos-token`) |

Les identifiants sont affichés à la fin du playbook Ansible.

---

## Load & chaos testing

PetClinic sert de cible. **k6** envoie une charge réaliste, **Chaos Mesh** injecte des pannes pendant cette charge, et Grafana montre les deux sur le même écran. Chaque test se termine par un verdict : les seuils (`thresholds`) de k6 sont tenus ou non.

> **Guide détaillé : [docs/load-and-chaos-testing.md](docs/load-and-chaos-testing.md).** Il explique les notions, comment lire chaque panneau du dashboard pendant un test, et compare, figures à l'appui, les résultats attendus et mesurés de chaque test. Cette section-ci résume l'installation et l'usage.

### Architecture

```mermaid
flowchart LR
  subgraph cp[Control planes]
    k6[k6 runner<br/>TestRun]
  end
  subgraph workers[Workers]
    gw[api-gateway x2] --> cust[customers-service x2]
    gw --> vis[visits-service x2]
    gw --> vets[vets-service x2]
    cust & vis & vets --> db[(MySQL)]
    gw -. registre .-> eureka[discovery-server]
    cm[Chaos Mesh<br/>chaos-daemon] -. pannes .-> cust & vis & db & gw
  end
  k6 -- HTTP --> gw
  k6 -- remote write --> prom[Prometheus]
  prom -- PodMonitor --> gw & cust & vis & vets
  prom -- PodMonitor --> cmc[chaos-controller-manager]
  prom --> graf[Grafana<br/>PetClinic - load & chaos]
```

| Composant | Fichiers | Rôle |
|-----------|----------|------|
| PetClinic | `gitops/apps/petclinic.yaml`, `gitops/petclinic/` | Chart de la branche `helm-chart` du fork, épinglé sur un commit. MySQL, 2 pods par service exposé, PodMonitor, dashboards |
| k6-operator | `gitops/apps/k6-operator.yaml`, `gitops/k6-operator/` | Opérateur des `TestRun`, dashboard officiel « k6 Prometheus » |
| Chaos Mesh | `gitops/apps/chaos-mesh.yaml`, `gitops/chaos-mesh/` | Contrôleur, `chaos-daemon` (containerd), dashboard et ingress, RBAC limité au namespace `petclinic` |
| Prometheus | `gitops/kube-prometheus-stack/values.yaml` | Récepteur remote write activé pour k6 |
| Scénarios k6 | `tests/load/` | `smoke`, `load`, `stress`, `soak` et le modèle de `TestRun` |
| Expériences | `tests/chaos/` | Une expérience par fichier, avec son hypothèse |

Les `TestRun` et les expériences ne sont **pas** synchronisés par Argo CD. Ils sont lancés à la demande avec `make`. Une ressource synchronisée serait relancée à chaque sync, et resterait `OutOfSync` une fois terminée.

### Choix

- **k6 tourne sur les control planes**, grâce à un `nodeSelector` et une toleration dans `tests/load/testrun.yaml`. Sur les workers, il prendrait du CPU aux pods qu'il mesure. Il est limité à 1 CPU sur les 2 d'un control plane. L'alternative est de lancer k6 en local, contre l'ingress : `k6 run -e BASE_URL=https://petclinic.homelab.local tests/load/scripts/smoke.js`. Il faut alors que la CA soit reconnue par la machine.
- **k6 cible le Service `api-gateway`**, sans passer par Traefik. On mesure ainsi PetClinic seul. Pour inclure l'ingress : `K6_ARGS="-e BASE_URL=https://petclinic.homelab.local"`.
- **Chaos Mesh ne peut injecter que dans les namespaces annotés** `chaos-mesh.org/inject: enabled` (`enableFilterNamespace`). Argo CD pose cette annotation sur `petclinic` uniquement. Un sélecteur erroné ne peut donc pas casser `kube-system` ou Longhorn.
- **Aucun secret dans Git.** Les mots de passe MySQL sont générés par `make petclinic-secret`. Le jeton du dashboard Chaos Mesh est demandé à l'API par `make chaos-token`, il expire au bout de 8 heures.
- **Les VMs ont un CPU de type `x86-64-v2-AES`** (`terraform/main.tf`). Avec le type par défaut de Proxmox, `qemu64`, MySQL 8.4 s'arrête aussitôt : `Fatal glibc error: CPU does not support x86-64-v2`.
- **Toutes les versions sont épinglées** : charts, images (`grafana/k6:2.4.0`, PetClinic `4.1.2`, `mysql:8.4.13`, `pause:3.10.1`), commit du chart PetClinic et du dépôt de configuration.

### Budget de ressources

Le détail est dans `gitops/petclinic/values.yaml`. En résumé, sur 3 workers de 2 CPU et 5,7 Gio allouables chacun :

| | CPU demandé | Mémoire |
|---|---|---|
| Composants du cluster (avant) | ~1,4 | ~0,8 Gio |
| PetClinic (12 pods) | 1,6 | 8,25 Gio |
| Chaos Mesh (contrôleur, dashboard, 3 daemons) | ~0,1 | ~0,7 Gio |
| **Reste** | **~2,9** | **~7,4 Gio** |

Les JVM n'ont pas de limite CPU, et la limite mémoire est égale à la demande. k6 tourne sur les control planes : il est hors de ce budget.

### Installation

Les Applications sont créées par `app-of-apps` dès que les fichiers de `gitops/apps/` sont sur la branche `main` de GitHub. Elles sont en sync manuelle, comme les autres :

```bash
make petclinic-secret          # une seule fois, avant le premier sync de PetClinic
argocd app sync petclinic      # ou depuis l'interface d'Argo CD
argocd app sync k6-operator
argocd app sync chaos-mesh     # après petclinic : son RBAC est dans le namespace petclinic
```

Sur un cluster existant, il faut aussi synchroniser `kube-prometheus-stack` pour activer le récepteur remote write. Sur un nouveau cluster, Ansible l'installe directement avec ces values.

### Lancement

```bash
make load-smoke                                     # 2 utilisateurs, 1 minute : tout répond ?
make load-run SCENARIO=load                         # paliers jusqu'à 15 utilisateurs (~15 min)
make load-run SCENARIO=load K6_ARGS="-e VUS=30"     # variables des scripts : VUS, STEP, MAX_RATE, RATE, DURATION
make load-run SCENARIO=stress                       # de 5 à 60 sessions/s, jusqu'à la dégradation
make load-run SCENARIO=soak K6_ARGS="-e DURATION=2h"

make chaos-list                                     # expériences disponibles et en cours
make chaos-run EXPERIMENT=network-delay-mysql       # injecter une panne
make chaos-stop                                     # tout arrêter

make demo EXPERIMENT=pod-kill-customers             # charge constante, panne après 2 min, verdict
```

| Scénario | Exécuteur | Charge | Seuils |
|----------|-----------|--------|--------|
| `smoke` | `constant-vus` | 2 VUs, 1 min, tous les parcours à chaque itération | p95 < 1 s, erreurs < 1 % |
| `load` | `ramping-vus` | Paliers de `VUS`/3 utilisateurs, tenus `STEP` (3 min) | p95 < 800 ms, erreurs < 1 % |
| `stress` | `ramping-arrival-rate` | 5 → `MAX_RATE` (60) sessions/s en 10 min | p95 < 2 s, erreurs < 5 %, < 100 itérations abandonnées |
| `soak` | `constant-arrival-rate` | `RATE` (5) sessions/s pendant `DURATION` (30 min) | p95 < 800 ms, erreurs < 1 % |

Une session consulte des données dans 80 % des cas : vétérinaires, puis le détail d'un propriétaire, agrégé par la gateway. Dans 20 % des cas, elle enregistre : nouveau propriétaire, animal, visite, puis vérification que la visite apparaît. Toutes les données sont générées, aucun identifiant n'est codé en dur.

La liste complète des propriétaires n'est lue qu'une fois par `setup()`, avant le test, puis dans 1 % des sessions (`OWNER_LIST_RATIO`). Elle n'est pas paginée et grossit à chaque enregistrement : 4 209 propriétaires, soit 977 Ko et 2 à 5 s sans charge, après quelques soaks. Lue à chaque session, ou à la première session de chaque VU, elle devenait le goulot d'étranglement et faisait échouer l'état stable avant toute panne.

### Lecture des résultats

- **Terminal** : `make load-run` affiche le résumé de k6, puis `PASS` ou `FAIL`. Le code de sortie de k6 est 0 si tous les seuils sont tenus, 99 sinon.
- **Grafana → « PetClinic - load & chaos »** : la charge et le taux d'erreur vus par k6, la latence moyenne et maximale par route à la gateway, les requêtes et les 5xx par service, les pods disponibles et le CPU, puis les mécanismes qui expliquent une panne : pools de connexions MySQL (Hikari) et circuit breakers de la gateway. Les expériences avec une durée apparaissent en bandes rouges, et chaque injection, y compris un pod-kill instantané, en marque orange. La variable « Test » filtre sur un `testid`, affiché au lancement. Un 503 de la gateway en quelques millisecondes signifie qu'elle n'a trouvé aucune instance du service.
- **Le p95 de k6 n'est fiable que dans le résumé de fin de test.** La sortie Prometheus de k6 envoie des percentiles calculés depuis le début du test : une minute lente y reste visible jusqu'à la fin. C'est pourquoi le dashboard de démo mesure la latence à la gateway, par intervalle. Le dashboard officiel « k6 Prometheus » a la même limite.
- **Grafana → « k6 Prometheus »** : le dashboard officiel de k6, avec le détail par requête.
- **Grafana → « Spring Petclinic Metrics »** : les métriques métier de PetClinic.
- **Chaos Mesh** : https://chaos-mesh.homelab.local, l'historique et les événements des expériences.

Le guide détaille chaque panneau, son état sain et ses signes de problème : [Lire le dashboard pendant un test](docs/load-and-chaos-testing.md#3-lire-le-dashboard-pendant-un-test).

### Expériences

Chaque fichier de `tests/chaos/` commence par son hypothèse et l'état stable attendu. Les figures et les explications de chaque résultat sont dans le guide : [Résultats des expériences de chaos](docs/load-and-chaos-testing.md#6-résultats-des-expériences-de-chaos). Les résultats ci-dessous ont été mesurés le 30/11/2026 sur ce cluster, sous un soak de 8 sessions/s (~27 req/s). État stable : 0 erreur, latence moyenne à la gateway de 11 à 46 ms selon la route. Les latences sont des moyennes à la gateway sur la fenêtre de la panne.

| Expérience | Panne | Hypothèse | Résultat observé | Verdict |
|------------|-------|-----------|------------------|---------|
| `pod-kill-customers` | Kill d'un des 2 pods de customers-service | Le second pod prend le relais, < 1 % d'erreurs | **1,1 % d'erreurs** (144 sur 12 980), toutes sur les routes de customers, en 500 et 503, pendant ~1 min après le kill. Eureka ne retire le pod que 2 min 21 s plus tard (bail de 90 s, puis tâche d'éviction toutes les 60 s) : d'ici là, la gateway lui envoie encore des requêtes. p95 global : 32 ms. | Réfutée de peu : le seuil de 1 % n'est pas tenu |
| `pod-kill-discovery-server` | Kill du seul pod d'Eureka | Les clients gardent leur cache, aucune erreur pendant le redémarrage | **Aucune erreur pendant la panne**, grâce aux caches : l'hypothèse tient. Mais ~40 s après la réinscription des services, **101 erreurs 503** (1,9 % de la fenêtre) sur vets et sur la création de visites. Le nouvel Eureka démarre avec un registre vide, et la gateway en a récupéré une copie incomplète, gardée 30 s. | Confirmée pendant la panne, réfutée au redémarrage |
| `network-delay-mysql` | +200 ms sur les paquets de MySQL | Latence en hausse, aucune erreur, `/api/vet/vets` inchangé (cache) | **28 % d'erreurs.** customers passe de 34 ms à 2,75 s, et le détail propriétaire à 4,7 s. Le pool Hikari (10 connexions) s'épuise : jusqu'à 49 requêtes en attente, échec après 30 s. vets ralentit aussi (2,5 s) : son cache n'est actif qu'avec le profil Spring `production`, que le chart remplace, donc `/vets` lit MySQL. Des 503 en 1 ms s'y ajoutent : le `defaultCircuitBreaker` de la gateway, **partagé par toutes les routes**, s'est ouvert sur les échecs de customers et a refusé 651 appels. Retour à 0 erreur quand il se referme, une minute plus tard. | Réfutée |
| `network-partition-gateway-visits` | Coupure gateway ↔ visits-service, 2 min | `/api/visit/**` en erreur, le détail propriétaire reste en 200 grâce au circuit breaker (visites vides) | **163 erreurs 503, toutes sur `POST /api/visit/...`.** Le détail propriétaire reste en 200 mais passe de 10 ms à 1,9 s : le circuit breaker répond après le délai d'attente vers visits-service. Aucune erreur sur les autres routes, et retour immédiat à l'état stable. | Confirmée (au prix de la latence) |
| `stress-cpu-customers` | 2 CPU brûlés dans chaque pod customers, 3 min | Latence en hausse, voisins ralentis (pas de limite CPU), aucune erreur | Le stress prend bien effet : les pods customers montent à 1,3 et 1,7 cœur, et leurs nœuds sont à 100 %. Pourtant, **aucune erreur**, et customers ne passe que de 66 à 74 ms. Les requêtes sont courtes, et la part CPU des JVM reste suffisante. | Réfutée : quasiment aucun effet |
| `workflow-cascade` | Kill, pause 90 s, MySQL lent 2 min, pause 90 s, stress CPU 2 min | Chaque panne a son effet, retour à l'état stable pendant les pauses | Les étapes s'enchaînent aux horaires prévus. Les effets sont ceux des expériences seules : kill à 12 % d'erreurs, MySQL lent à 28 %, stress à 0 %. Mais **les pauses de 90 s ne suffisent pas** : 7 % d'erreurs pendant chacune, car Eureka retire le pod tué après 2 min 15 s, et la gateway récupère ~1 min après le délai MySQL. Après le Workflow : 0 erreur sur 11 757 requêtes. | Partiellement confirmée |

**Tests de charge, sans panne** (détail et figures dans le [guide](docs/load-and-chaos-testing.md#5-résultats-des-tests-de-charge)) :

- `smoke` et `load` : **PASS**, 0 erreur, p95 de 25 à 28 ms jusqu'à 47 req/s.
- `stress` : aucune erreur jusqu'à ~150 req/s (~45 sessions/s), puis le nœud de MySQL sature, le circuit breaker partagé de la gateway s'ouvre, et toutes les routes relayées répondent 503 : 19 % d'erreurs. Le p95 n'est pourtant que de 180 ms, car des échecs rapides tirent le p95 vers le bas.

**Ce que ces expériences montrent sur PetClinic :**

- **La découverte de services est le point faible.** Les erreurs les plus longues viennent d'Eureka : retrait tardif d'un pod tué, registre vide au redémarrage. Plus de réplicas n'y change rien. Les pistes sont un bail Eureka plus court, des tentatives de la gateway vers une autre instance, ou un registre par Services Kubernetes au lieu d'Eureka.
- **Une base lente fait plus de dégâts qu'un CPU saturé.** Le pool de connexions transforme 200 ms de latence en délais d'attente de 30 s.
- **Le circuit breaker par défaut de la gateway étend une panne à tout le monde.** Il est partagé par toutes les routes : les échecs de customers font refuser aussi vets et visits. Un circuit breaker par route l'éviterait.
- **Le circuit breaker de la gateway fonctionne.** Il dégrade le détail propriétaire au lieu de le casser. Il coûte toutefois le délai d'attente vers le service à chaque requête, en attendant de s'ouvrir.

### NetworkChaos et Cilium

Chaos Mesh injecte les pannes réseau avec `tc` et `iptables`/`ipset`, **dans le namespace réseau du pod**. Cilium n'y intervient pas : il agit côté hôte, sur l'interface `veth` et en eBPF. Les deux cohabitent, y compris avec le chiffrement WireGuard, qui s'applique après la sortie du pod.

La limite vient de **kube-proxy**, que ce cluster conserve (Cilium ne le remplace pas ici). Quand un pod appelle un Service, il envoie ses paquets vers l'IP du Service (ClusterIP). La traduction vers l'IP du pod destinataire n'a lieu qu'une fois sur l'hôte. Dans le pod source, un filtre `target` sur les IP des pods destinataires ne voit donc jamais passer ce trafic.

Conséquences pour les expériences :

- **PetClinic → MySQL** passe par un Service. Le délai est donc injecté **côté MySQL**, sur ses réponses, qui vont directement aux IP des pods clients (`network-delay-mysql`).
- **gateway → services** passe par Eureka, qui donne directement les IP des pods. Une partition avec `target` fonctionne (`network-partition-gateway-visits`).

Ce fonctionnement a été vérifié sur le cluster. `network-delay-mysql` pose bien un `netem` de 200 ms dans `mysql-0`, et la latence des services qui lisent la base augmente. `network-partition-gateway-visits` coupe uniquement les routes de visits-service.

### Limites connues

- **Un seul pod** pour config-server, discovery-server, admin-server et MySQL : le chart ne les réplique pas. Ce sont des points de défaillance uniques, et de bonnes cibles d'expérience.
- **Eureka retire tard un pod tué.** Il attend l'expiration du bail (90 s), puis le passage suivant de sa tâche d'éviction (toutes les 60 s) : 2 min 24 s mesurées. La gateway envoie encore des requêtes au pod disparu pendant ce temps.
- **La liste des propriétaires n'est pas paginée** (`GET /api/customer/owners`). Son coût grandit avec la base. C'est une limite de PetClinic, que les scénarios contournent en la lisant rarement.
- **JVMChaos est impossible avec ce chart.** Chaos Mesh doit écrire l'agent Byteman dans le conteneur (`/usr/local/byteman/lib`), or le chart fixe `readOnlyRootFilesystem: true` dans son template. Sur le cluster, l'expérience échouait en boucle avec `mkdir: Read-only file system`. Elle a été retirée de `tests/chaos/` plutôt que d'affaiblir la sécurité du chart.
- **Un circuit breaker unique pour toutes les routes de la gateway** (`defaultCircuitBreaker`, dans le code de PetClinic). C'est une limite de l'application : la panne d'un service fait répondre 503 aux autres.
- **Pas de limite CPU sur les JVM.** Sous `stress`, le worker de MySQL a saturé, et des composants d'infrastructure du même nœud ont échoué leurs sondes (MetalLB a redémarré son conteneur `frr`).
- **Le dashboard Chaos Mesh garde son historique sur un `emptyDir`.** L'historique est perdu si son pod redémarre. Les expériences elles-mêmes sont dans Git.
- **Les scénarios font grossir la base** : une session sur cinq crée un propriétaire, un animal et une visite, soit environ 1,6 propriétaire par seconde à 8 sessions/s. Pour repartir de zéro, il faut supprimer le volume `data-mysql-0`.

---

## Structure du repo

```
├── terraform/          # Création des VMs Proxmox
├── ansible/
│   ├── site.yml        # Point d'entrée unique
│   ├── inventory.yml   # Généré par Terraform
│   ├── group_vars/     # Variables globales (réseau, VIP, chemins)
│   └── roles/          # Un rôle par composant
├── gitops/
│   ├── apps/           # Applications ArgoCD (app-of-apps)
│   └── <app>/          # Values Helm et manifests, partagés avec Ansible
├── tests/
│   ├── load/           # Scénarios k6 et modèle de TestRun (make load-run)
│   └── chaos/          # Expériences Chaos Mesh (make chaos-run)
└── docs/
    ├── load-and-chaos-testing.md   # Guide : lecture des métriques, résultats attendus et mesurés
    ├── images/         # Figures des résultats, tracées depuis Prometheus
    └── scripts/        # plot_results.py, qui trace ces figures
```

## Reset

```bash
make destroy
# Supprimer le template depuis pve1 si nécessaire :
qm destroy 9004 --purge
```
