# Flask + MongoDB on Kubernetes (Minikube)

A Python Flask API backed by MongoDB, deployed on a local Minikube cluster with:

- a Flask **Deployment** (2 replicas) behind a **NodePort Service**
- a MongoDB **StatefulSet** with **authentication enabled**, behind a **headless ClusterIP Service**
- a **PersistentVolume** and **PersistentVolumeClaim** for MongoDB data
- a **HorizontalPodAutoscaler** (2 to 5 replicas, 70% CPU target)
- **resource requests and limits** on every container (request 0.2 CPU / 250M, limit 0.5 CPU / 500M)

## Architecture

```
            Your machine (localhost:5000)
                     |
                     |  kubectl port-forward  /  NodePort 30080
                     v
 +-------------------- Minikube cluster, namespace: flask-mongo --------------------+
 |                                                                                  |
 |   Service: flask-service (NodePort 5000 -> 30080)                                |
 |        |  load-balances across                                                   |
 |        v                                                                         |
 |   Deployment: flask-app  [pod] [pod] (+ up to 3 more, added by the HPA)          |
 |        |  mongodb://admin:***@mongodb.flask-mongo.svc.cluster.local:27017        |
 |        v                                                                         |
 |   Service: mongodb (headless ClusterIP, internal only)                           |
 |        v                                                                         |
 |   StatefulSet: mongodb -> pod mongodb-0 (auth on) -> PVC mongodb-pvc -> PV       |
 |                                                       (hostPath /data/mongodb)   |
 +----------------------------------------------------------------------------------+
```

## Repository layout

| File | Purpose |
|------|---------|
| `app.py` | Flask application. Builds an authenticated MongoDB URI from environment variables. |
| `requirements.txt` | Pinned Python dependencies (Flask, Werkzeug, pymongo, gunicorn). |
| `Dockerfile` | Container image for the Flask app. |
| `.dockerignore` | Keeps the venv, secrets and manifests out of the image. |
| `.env.example` | Sample environment file for running locally (Part 1). |
| `k8s/00-namespace.yaml` | `flask-mongo` namespace. |
| `k8s/01-mongodb-secret.yaml` | MongoDB root username and password. |
| `k8s/02-mongodb-pv-pvc.yaml` | PersistentVolume and PersistentVolumeClaim for MongoDB. |
| `k8s/03-mongodb-service.yaml` | Headless ClusterIP Service for MongoDB. |
| `k8s/04-mongodb-statefulset.yaml` | MongoDB StatefulSet with authentication. |
| `k8s/05-flask-deployment.yaml` | Flask Deployment, 2 replicas. |
| `k8s/06-flask-service.yaml` | NodePort Service for Flask. |
| `k8s/07-flask-hpa.yaml` | HorizontalPodAutoscaler for Flask. |

## Code changes for authentication

The original `app.py` read only `MONGODB_URI`. The updated version still honours `MONGODB_URI` if it is set (so Part 1 works unchanged). If it is not set, the app builds the URI from separate variables:

| Variable | Source in Kubernetes | Example |
|----------|----------------------|---------|
| `MONGO_HOST` | Deployment env | `mongodb.flask-mongo.svc.cluster.local` |
| `MONGO_PORT` | Deployment env | `27017` |
| `MONGO_USERNAME` | Secret `mongodb-secret` | `admin` |
| `MONGO_PASSWORD` | Secret `mongodb-secret` | (secret) |
| `MONGO_AUTH_SOURCE` | Deployment env | `admin` |
| `MONGO_DB` | Deployment env | `flask_db` |

The resulting URI is `mongodb://<user>:<password>@<host>:<port>/?authSource=admin`. The username and password go through `urllib.parse.quote_plus`, so characters such as `@` or `:` in the password do not break the URI. The app also returns HTTP 400 when a POST body is not a JSON object, where the original code would crash with a 500.

## Prerequisites

- Ubuntu 22.04 (or any Linux) with Docker installed and your user in the `docker` group
- `kubectl` and `minikube`
- A Docker Hub account (or any other container registry)

## 1. Build and push the Docker image

The published image is `bruten/flask-mongodb-app:1.0` on Docker Hub (https://hub.docker.com/r/bruten/flask-mongodb-app). `k8s/05-flask-deployment.yaml` already points at it, so you can skip this section if you only want to deploy.

```bash
cd flask-mongodb-app

# Build the image and tag it with your registry username
docker build -t <your-dockerhub-username>/flask-mongodb-app:1.0 .

# Optional: confirm the image exists
docker images | grep flask-mongodb-app

# Log in to Docker Hub (prompts for username and an access token or password)
docker login

# Push the image to the registry
docker push <your-dockerhub-username>/flask-mongodb-app:1.0
```

To use a different registry, change the tag prefix. For example, GitHub Container Registry uses `ghcr.io/<github-user>/flask-mongodb-app:1.0` with `docker login ghcr.io`.

**Without a registry:** `minikube image load <your-dockerhub-username>/flask-mongodb-app:1.0` copies a local image straight into the Minikube node. The Deployment uses `imagePullPolicy: IfNotPresent`, so it will use the loaded image.

## 2. Start Minikube

```bash
minikube start --driver=docker --cpus=2 --memory=4096
minikube addons enable metrics-server     # required by the HPA
kubectl get nodes                          # STATUS should be Ready
```

## 3. Set the image name and the MongoDB password

```bash
# Point the Deployment at your image
sed -i 's|<your-dockerhub-username>|YOUR_DOCKERHUB_USERNAME|' k8s/05-flask-deployment.yaml

# Change the default password in the Secret before deploying
nano k8s/01-mongodb-secret.yaml
```

## 4. Deploy

```bash
kubectl apply -f k8s/00-namespace.yaml   # create the namespace first
kubectl apply -f k8s/                     # create everything else

# Wait until MongoDB and Flask are ready
kubectl -n flask-mongo rollout status statefulset/mongodb
kubectl -n flask-mongo rollout status deployment/flask-app

kubectl -n flask-mongo get all,pv,pvc,hpa
```

Expected state: `mongodb-0` and two `flask-app-*` pods `Running` and `1/1` ready, `mongodb-pvc` `Bound`, and the HPA showing `2` replicas.

## 5. Access the application

**Option A: port-forward to localhost (recommended)**

```bash
kubectl -n flask-mongo port-forward svc/flask-service 5000:5000
# leave this running, open a second terminal:
curl http://localhost:5000/
```

**Option B: NodePort**

```bash
minikube service flask-service -n flask-mongo --url   # prints e.g. http://192.168.49.2:30080
curl http://$(minikube ip):30080/
```

## 6. Test the endpoints

```bash
curl http://localhost:5000/
# Welcome to the Flask app! The current time is: <Date and Time>

curl -X POST -H "Content-Type: application/json" \
     -d '{"sampleKey":"sampleValue"}' http://localhost:5000/data
# {"status":"Data inserted"}

curl http://localhost:5000/data
# [{"sampleKey":"sampleValue"}]
```

## DNS resolution inside the cluster

Kubernetes runs a DNS server called **CoreDNS** in the `kube-system` namespace, exposed through the `kube-dns` Service (usually at `10.96.0.10`). When the kubelet starts a pod, it writes `/etc/resolv.conf` inside that pod. The output below was captured from a Flask pod:

```
search flask-mongo.svc.cluster.local svc.cluster.local cluster.local
nameserver 10.96.0.10
options ndots:5
```

- `nameserver` sends every DNS lookup from the pod to CoreDNS.
- `search` lists suffixes that are tried in order for short names. That is why the short name `mongodb` works from any pod in the `flask-mongo` namespace.
- `ndots:5` means any name with fewer than 5 dots gets the search suffixes tried first.

CoreDNS watches the Kubernetes API and creates records for every Service:

| Name | Resolves to |
|------|-------------|
| `<service>.<namespace>.svc.cluster.local` (normal Service) | the Service's stable ClusterIP. kube-proxy then forwards traffic to a healthy pod. |
| `<service>.<namespace>.svc.cluster.local` (headless Service) | the IPs of the ready pods directly |
| `<pod>.<service>.<namespace>.svc.cluster.local` (StatefulSet pod behind a headless Service) | that one pod's IP, e.g. `mongodb-0.mongodb.flask-mongo.svc.cluster.local` |

**How the Flask app reaches MongoDB:**

1. The Deployment sets `MONGO_HOST=mongodb.flask-mongo.svc.cluster.local`.
2. pymongo asks the pod's resolver for that name. The resolver sends the query to CoreDNS at `10.96.0.10`.
3. CoreDNS answers with the IP of `mongodb-0`, because `mongodb` is a headless Service.
4. pymongo opens a TCP connection to `<pod-ip>:27017` and authenticates as `admin` against the `admin` database.

Pod IPs change every time a pod is recreated, but the DNS name stays the same and CoreDNS updates its answer. This is why the app uses a name and never a hard-coded IP. During testing, both `mongodb.flask-mongo.svc.cluster.local` and `mongodb-0.mongodb` resolved to the MongoDB pod IP `10.244.0.7` from inside a Flask pod.

The fully qualified name is used on purpose. The short name `mongodb` would also work, but the FQDN makes the target explicit and keeps working if the Flask app is later moved to another namespace.

## Resource requests and limits

| | CPU | Memory |
|---|---|---|
| **Request** | `200m` (0.2 core) | `250M` |
| **Limit** | `500m` (0.5 core) | `500M` |

Both the Flask and MongoDB containers use these values.

- **Requests** are what the scheduler reserves. A pod is placed only on a node with at least this much unreserved CPU and memory. Requests also define the 100% baseline for the HPA: a 70% CPU target means 70% of `200m`, about `140m` per pod.
- **Limits** are the hard ceiling at runtime. A container that tries to use more CPU than its limit is **throttled**, meaning it slows down. A container that uses more memory than its limit is **OOM-killed** and restarted, because memory cannot be throttled.
- **Why both:** without requests, the scheduler cannot pack pods sensibly and the HPA cannot compute utilisation. Without limits, one misbehaving pod (a memory leak, or a traffic spike) can starve every other pod on the node. Because the request is lower than the limit, these pods get the **Burstable** QoS class: they are guaranteed 0.2 CPU and can burst to 0.5 when spare capacity exists.
- **MongoDB specifics:** by default MongoDB's WiredTiger cache takes about 50% of (RAM - 1 GB) and may read the host's RAM instead of the container limit. The StatefulSet passes `--wiredTigerCacheSizeGB 0.25` so mongod stays well under the 500M limit and is not OOM-killed.

## Design choices

| Decision | Chosen | Alternatives considered | Reasoning |
|----------|--------|-------------------------|-----------|
| Base image | `python:3.9-slim` | `python:3.10+`, `alpine` | `pymongo==3.12.0` (pinned by the assignment) publishes prebuilt wheels only up to CPython 3.9. Newer Pythons would compile it from source, which needs a compiler in the image. Alpine uses musl libc, so most wheels don't apply and builds are slower. Upgrading pymongo and Python together is the long-term fix. |
| WSGI server | `gunicorn` (2 workers) | `flask run` | The Flask dev server is single-process and its docs say not to use it in production. Gunicorn handles concurrent requests, which matters for the HPA load test. |
| Container user | non-root UID 10001 | root | Least privilege. A compromised process has fewer rights. |
| MongoDB version | `mongo:6.0` | `mongo:latest` (8.x) | pymongo 3.12 is officially tested up to MongoDB 5.0/6.0. Pinning a major version also makes deployments reproducible. |
| MongoDB workload | StatefulSet, 1 replica | Deployment; 3-member replica set | A StatefulSet gives a stable pod name (`mongodb-0`) and a stable storage binding. A replica set adds high availability but needs keyfile auth and an init job, which is more than a local single-node cluster needs. |
| MongoDB Service | Headless ClusterIP | Normal ClusterIP, NodePort, LoadBalancer | ClusterIP-type Services are unreachable from outside the cluster, which meets the "internal only" requirement. Headless is the governing Service a StatefulSet expects and gives per-pod DNS names. NodePort and LoadBalancer would expose the database externally. |
| Authentication | Root user from a Secret via `MONGO_INITDB_ROOT_*` | Plain-text env values; separate app user | A Secret keeps credentials out of the pod spec and the image. A dedicated least-privilege app user (created by an init script) would be the next step for production. |
| Storage | Static `hostPath` PV + PVC, `Retain` | `volumeClaimTemplates` with Minikube's default `standard` StorageClass | The assignment explicitly asks for a PV and a PVC. A static PV makes both visible. `Retain` stops data from being deleted with the claim. Minikube persists `/data` across restarts. `volumeClaimTemplates` is the better choice when MongoDB has more than one replica. |
| Flask Service | NodePort | LoadBalancer, Ingress | NodePort works on Minikube without extra add-ons, and `kubectl port-forward` gives a localhost URL. LoadBalancer needs `minikube tunnel`. Ingress needs an ingress controller and is overkill for one service. |
| Probes | HTTP `/` for Flask; TCP startup, readiness and liveness probes for MongoDB | `mongosh` exec probe | `/` does not touch the database, so a MongoDB outage does not cause every Flask pod to restart. A TCP probe is cheap, while a `mongosh` probe starts a Node.js process on every check, which is expensive under a 0.5 CPU / 500M limit. The startup probe protects the slow first-start initialisation from being cut short by a liveness restart. |
| Namespace | `flask-mongo` | `default` | Groups all resources together, allows `kubectl delete ns flask-mongo` cleanup, and gives a clear DNS suffix. |

## Testing scenarios

The results below come from a test run of these exact manifests on a local single-node cluster (kind with Kubernetes v1.33 on Docker Desktop, metrics-server installed). The commands are the same on Minikube; only the cluster start-up command differs.

### 1. Database interaction

```bash
kubectl -n flask-mongo port-forward svc/flask-service 5000:5000 &
curl -X POST -H "Content-Type: application/json" -d '{"sampleKey":"sampleValue"}' http://localhost:5000/data
curl http://localhost:5000/data
```

Result: `{"status":"Data inserted"}` was returned, followed by `[{"sampleKey":"sampleValue"}]`.

### 2. Authentication is enforced

Connect without credentials from a temporary pod:

```bash
kubectl -n flask-mongo run mongo-noauth --rm -it --image=mongo:6.0 --restart=Never -- \
  mongosh "mongodb://mongodb:27017/flask_db" --eval "db.data.find().toArray()"
```

Result: `MongoServerError: command find requires authentication`. Reads without credentials are rejected. (The same check through pymongo returned `OperationFailure: command find requires authentication, code 13 Unauthorized`.)

### 3. Data persistence

```bash
kubectl -n flask-mongo delete pod mongodb-0
kubectl -n flask-mongo wait --for=condition=ready pod/mongodb-0 --timeout=180s
curl http://localhost:5000/data
```

Result: the StatefulSet recreated `mongodb-0`, which re-attached `mongodb-pvc`, and `GET /data` still returned `[{"sampleKey":"sampleValue"}]`. (Restart the `port-forward` if it dropped.)

### 4. DNS resolution

```bash
kubectl -n flask-mongo exec deploy/flask-app -- python -c \
  "import socket; print(socket.gethostbyname('mongodb.flask-mongo.svc.cluster.local'))"
kubectl -n flask-mongo get pod mongodb-0 -o wide
```

Result: the name resolved to `10.244.0.7`, the same IP shown for `mongodb-0`.

### 5. Autoscaling under high traffic

Generate load from inside the cluster with 10 parallel request loops:

```bash
kubectl -n flask-mongo run load-generator --image=busybox:1.36 --restart=Never -- /bin/sh -c \
  "for i in 1 2 3 4 5 6 7 8 9 10; do (while true; do wget -q -O- http://flask-service:5000/ > /dev/null; done) & done; wait"

kubectl -n flask-mongo get hpa flask-app-hpa -w
```

Observed (sampled every 20 s):

| Time since load start | CPU (avg / target) | Replicas |
|---|---|---|
| 0 s | 1% / 70% | 2 |
| 20 s | 40% / 70% | 2 |
| 40 s | 245% / 70% | 4 |
| 60 s | 245% / 70% | 5 (max) |
| 80-140 s | 177-213% / 70% | 5 |

Stop the load and watch the scale-down:

```bash
kubectl -n flask-mongo delete pod load-generator
kubectl -n flask-mongo get hpa flask-app-hpa -w
```

The HPA waits for its default 5-minute scale-down stabilisation window, then returns to 2 replicas.

### Issues encountered

- **CPU stays above target at 5 replicas.** 10 tight loops produce more load than 5 pods x 0.5 CPU can handle, so utilisation stays above 70% at `maxReplicas`. This is expected: the HPA is capped at 5, and each pod is throttled at its limit.
- **`<unknown>/70%` in the HPA target** means metrics-server is not running or has not collected data yet. Run `minikube addons enable metrics-server` and wait about a minute.
- **MongoDB password changes are ignored** after the first start. `MONGO_INITDB_*` only runs when `/data/db` is empty. To reset, delete the StatefulSet and PVC, then the PV, clear `/data/mongodb` on the node (`minikube ssh -- sudo rm -rf /data/mongodb`), and re-apply.
- **MongoDB OOMKilled on first start (Docker Desktop Kubernetes only).** On Docker Desktop's built-in cluster, `/data` on the node is RAM-backed (tmpfs). Files that MongoDB wrote to the hostPath volume therefore showed up as about 300 MB of `shmem` in the pod's memory usage (`/sys/fs/cgroup/memory.stat`). When the image's init script started `mongosh` to create the root user, the container went over its 500M limit and was killed. The restart then left a data directory with no root user, so every login failed with `UserNotFound`. Two fixes: a `startupProbe` now gives initialisation up to 5 minutes before liveness checks begin, and on Docker Desktop the PV's `hostPath` should point at a disk-backed directory such as `/var/lib/k8s-pvs/mongodb-data`. On Minikube, `/data` is disk-backed and persisted, so the default path works as-is.
- **PV stuck in `Released`** after the PVC is deleted. This is the expected effect of `Retain`. Delete and re-create the PV (`kubectl delete pv mongodb-pv && kubectl apply -f k8s/02-mongodb-pv-pvc.yaml`).

## Screenshots

Captured from a deployment of these manifests on Docker Desktop's built-in Kubernetes (kubeadm, v1.36, metrics-server installed).

**All resources running.** 5 Flask pods, MongoDB, both Services, the Bound PVC and the HPA. This was taken just after the load test, while the HPA was still at 5 replicas during its scale-down window.

![All resources running](screenshots/1-resources.png)

**App reachable on localhost** through `kubectl port-forward svc/flask-service 5000:5000`.

![App in the browser](screenshots/2-browser.png)

**POST and GET `/data`.** Data is written to and read back from the authenticated MongoDB. The GET returns two documents because the POST had been run once before.

![POST and GET /data](screenshots/3-curl.png)

**DNS configuration inside a Flask pod.** Queries go to CoreDNS at `10.96.0.10`, with the namespace search path.

![DNS config inside a Flask pod](screenshots/4-dns.png)

**HPA scaling under load.** CPU goes above the 70% target and replicas increase from 2 to 4.

![HPA scaling from 2 to 4](screenshots/5-hpa-progress.png)

**HPA at the maximum of 5 replicas.**

![HPA at 5 replicas](screenshots/5-hpa.png)

## Cookie point: why use a Python virtual environment?

- **Isolation:** each project gets its own packages, so this project's Flask 2.0.2 does not conflict with another project's Flask 3.x.
- **Reproducibility:** `requirements.txt` pins exact versions, so teammates, CI and the Docker image install the same set.
- **System safety:** the OS's own tools depend on the system Python. Installing packages globally can break them, and recent Ubuntu releases block global `pip install` for this reason (PEP 668).
- **No root needed:** packages install into a folder the user owns.
- **Easy reset:** delete `venv/` and recreate it from `requirements.txt`.

## Cleanup

```bash
kubectl delete namespace flask-mongo   # removes everything in the namespace
kubectl delete pv mongodb-pv           # PVs are cluster-scoped
minikube stop                          # or: minikube delete
```
