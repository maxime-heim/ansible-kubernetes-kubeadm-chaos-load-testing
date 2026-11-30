# Run Terraform and Ansible from the repo root.
#
# Extra options:
#   make apply TF_ARGS="-auto-approve"
#   make deploy ANSIBLE_ARGS="-v"
#   make load-run SCENARIO=load K6_ARGS="-e VUS=30"

TF_DIR      := terraform
ANSIBLE_DIR := ansible

TF_ARGS      ?=
ANSIBLE_ARGS ?=

# Load and chaos tests (tests/)
SCENARIO   ?= smoke
K6_ARGS    ?=

MAKEFLAGS += --no-print-directory

TF      := terraform -chdir=$(TF_DIR)
# ansible.cfg is only read from the current directory, hence the cd.
ANSIBLE := cd $(ANSIBLE_DIR) &&

.DEFAULT_GOAL := help
.PHONY: help setup up init fmt validate plan apply output destroy galaxy syntax ping wait deploy
.PHONY: petclinic-secret load-smoke load-run load-clean

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} \
		/^##@ / {printf "\n%s\n", substr($$0, 5)} \
		/^[a-z-]+:.*## / {printf "  %-17s %s\n", $$1, $$2}' $(firstword $(MAKEFILE_LIST))

##@ Full workflow

setup: ## Install Terraform providers and Ansible collections
	$(MAKE) init
	$(MAKE) galaxy

up: ## Create the VMs, wait for SSH, then deploy the cluster
	$(MAKE) apply
	$(MAKE) wait
	$(MAKE) deploy

##@ Terraform (TF_ARGS="...")

init: ## terraform init
	$(TF) init $(TF_ARGS)

fmt: ## terraform fmt
	$(TF) fmt $(TF_ARGS)

validate: ## terraform validate
	$(TF) validate $(TF_ARGS)

plan: ## terraform plan
	$(TF) plan $(TF_ARGS)

apply: ## terraform apply (also generates ansible/inventory.yml)
	$(TF) apply $(TF_ARGS)

output: ## terraform output
	$(TF) output $(TF_ARGS)

destroy: ## terraform destroy
	$(TF) destroy $(TF_ARGS)

##@ Ansible (ANSIBLE_ARGS="...")

galaxy: ## Install collections from requirements.yml
	$(ANSIBLE) ansible-galaxy collection install -r requirements.yml $(ANSIBLE_ARGS)

syntax: ## Check the playbook syntax
	$(ANSIBLE) ansible-playbook site.yml --syntax-check $(ANSIBLE_ARGS)

ping: ## Test the connection to the nodes
	$(ANSIBLE) ansible all -m ping $(ANSIBLE_ARGS)

wait: ## Wait until the nodes accept connections (5 min max)
	$(ANSIBLE) ansible all -m wait_for_connection -a "timeout=300"

deploy: ## Run site.yml (kubeadm cluster + addons)
	$(ANSIBLE) ansible-playbook site.yml $(ANSIBLE_ARGS)

##@ Tests (SCENARIO=... K6_ARGS="...")


petclinic-secret: ## Create the MySQL passwords of PetClinic, once, before its first sync
	@kubectl create namespace petclinic --dry-run=client -o yaml | kubectl apply -f - >/dev/null
	@if kubectl get secret petclinic-mysql -n petclinic >/dev/null 2>&1; then \
		echo "Secret petclinic-mysql already exists: kept (MySQL keeps the passwords of its volume)"; \
	else \
		kubectl create secret generic petclinic-mysql -n petclinic \
			--from-literal=password="$$(openssl rand -hex 16)" \
			--from-literal=root-password="$$(openssl rand -hex 16)"; \
	fi

load-smoke: ## Smoke test: 2 users, 1 minute, every journey
	tests/load/k6.sh run smoke $(K6_ARGS)

load-run: ## Run a load test: SCENARIO=smoke|load|stress|soak, K6_ARGS="-e VAR=..."
	tests/load/k6.sh run $(SCENARIO) $(K6_ARGS)

load-clean: ## Delete the finished TestRuns and their pods
	tests/load/k6.sh clean
