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
| Chaos testing | Chaos Mesh | Pannes injectées dans PetClinic : pods, réseau, CPU, JVM |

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

Une session consulte des données dans 80 % des cas : vétérinaires, propriétaires, puis le détail d'un propriétaire agrégé par la gateway. Dans 20 % des cas, elle enregistre : nouveau propriétaire, animal, visite, puis vérification que la visite apparaît. Toutes les données sont générées, aucun identifiant n'est codé en dur.

### Lecture des résultats

- **Terminal** : `make load-run` affiche le résumé de k6, puis `PASS` ou `FAIL`. Le code de sortie de k6 est 0 si tous les seuils sont tenus, 99 sinon.
- **Grafana → « PetClinic - load & chaos »** : la charge et la latence vues par k6, les requêtes et les 5xx vues par chaque service, les pods disponibles et le CPU. Les périodes d'expérience apparaissent en bandes rouges sur tous les panneaux. La variable « Test » filtre sur un `testid`, affiché au lancement.
- **Grafana → « k6 Prometheus »** : le dashboard officiel de k6, avec le détail par requête.
- **Grafana → « Spring Petclinic Metrics »** : les métriques métier de PetClinic.
- **Chaos Mesh** : https://chaos-mesh.homelab.local, l'historique et les événements des expériences.

### Expériences

Chaque fichier de `tests/chaos/` commence par son hypothèse et l'état stable attendu. Le tableau ci-dessous se complète en les lançant sous charge, avec `make demo EXPERIMENT=<nom>`.

| Expérience | Panne | Hypothèse | Résultat observé |
|------------|-------|-----------|------------------|
| `pod-kill-customers` | Kill d'un des 2 pods de customers-service | Le second pod prend le relais, < 1 % d'erreurs | _à observer_ |
| `pod-kill-discovery-server` | Kill du seul pod d'Eureka | Les clients gardent leur cache, aucune erreur pendant le redémarrage | _à observer_ |
| `network-delay-mysql` | +200 ms sur les paquets de MySQL, 3 min | Latence en hausse, aucune erreur, `/api/vet/vets` inchangé (cache) | _à observer_ |
| `network-partition-gateway-visits` | Coupure gateway ↔ visits-service, 2 min | `/api/visit/**` en erreur, le détail propriétaire reste en 200 grâce au circuit breaker (visites vides) | _à observer_ |
| `stress-cpu-customers` | 2 CPU brûlés dans chaque pod customers, 3 min | Latence en hausse, voisins ralentis (pas de limite CPU), aucune erreur | _à observer_ |
| `jvm-latency-customers` | +1 s sur `OwnerResource.findOwner` (Byteman), 3 min | Seules les routes du détail propriétaire ralentissent | _à observer_ |
| `workflow-cascade` | Kill, pause, MySQL lent, pause, stress CPU | Chaque panne a son effet, retour à l'état stable pendant les pauses | _à observer_ |

### NetworkChaos et Cilium

Chaos Mesh injecte les pannes réseau avec `tc` et `iptables`/`ipset`, **dans le namespace réseau du pod**. Cilium n'y intervient pas : il agit côté hôte, sur l'interface `veth` et en eBPF. Les deux cohabitent, y compris avec le chiffrement WireGuard, qui s'applique après la sortie du pod.

La limite vient de **kube-proxy**, que ce cluster conserve (Cilium ne le remplace pas ici). Quand un pod appelle un Service, il envoie ses paquets vers l'IP du Service (ClusterIP). La traduction vers l'IP du pod destinataire n'a lieu qu'une fois sur l'hôte. Dans le pod source, un filtre `target` sur les IP des pods destinataires ne voit donc jamais passer ce trafic.

Conséquences pour les expériences :

- **PetClinic → MySQL** passe par un Service. Le délai est donc injecté **côté MySQL**, sur ses réponses, qui vont directement aux IP des pods clients (`network-delay-mysql`).
- **gateway → services** passe par Eureka, qui donne directement les IP des pods. Une partition avec `target` fonctionne (`network-partition-gateway-visits`).

### Limites connues

- **Un seul pod** pour config-server, discovery-server, admin-server et MySQL : le chart ne les réplique pas. Ce sont des points de défaillance uniques, et de bonnes cibles d'expérience.
- **Cache Eureka.** Jusqu'à 95 s peuvent s'écouler avant que la gateway oublie un pod tué brutalement, ou découvre un nouveau pod.
- **Le dashboard Chaos Mesh garde son historique sur un `emptyDir`.** L'historique est perdu si son pod redémarre. Les expériences elles-mêmes sont dans Git.
- **Les scénarios font grossir la base** : une session sur cinq crée un propriétaire, un animal et une visite. Pour repartir de zéro, il faut supprimer le volume `data-mysql-0`.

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
└── tests/
    ├── load/           # Scénarios k6 et modèle de TestRun (make load-run)
    └── chaos/          # Expériences Chaos Mesh (make chaos-run)
```

## Reset

```bash
make destroy
# Supprimer le template depuis pve1 si nécessaire :
qm destroy 9004 --purge
```
