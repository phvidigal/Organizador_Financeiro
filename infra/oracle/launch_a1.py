"""Tenta criar a VM Arm Always Free da Oracle; roda no workflow `oracle-a1.yml`.

A máquina A1 (2 OCPU / 12 GB) vive sem vaga em São Paulo. Este script faz uma
tentativa por domínio de disponibilidade e sai; o agendamento do workflow repete
até dar certo. Passo a passo da conta e dos segredos em `docs/oracle-a1.md`.

O repositório é público, e o log de um workflow de repositório público também é:
**nada que venha da Oracle é impresso** — nem OCID, nem IP, nem o texto de erro,
que costuma citar OCIDs. Só saem frases fixas e o código HTTP. O IP da máquina
criada se vê no painel da Oracle.

Saída para o workflow (`$GITHUB_OUTPUT`): `done=true` quando a máquina existe
(criada agora ou antes), e aí o workflow se desliga.
"""

from __future__ import annotations

import os
import sys

DISPLAY_NAME = "organizador-financeiro"
SHAPE = "VM.Standard.A1.Flex"
OCPUS = 2
MEMORY_GB = 12
BOOT_VOLUME_GB = 50  # o Always Free dá 200 GB de bloco no total

REQUIRED = (
    "OCI_TENANCY_OCID",
    "OCI_USER_OCID",
    "OCI_FINGERPRINT",
    "OCI_PRIVATE_KEY",
    "OCI_REGION",
    "OCI_COMPARTMENT_OCID",
    "OCI_SUBNET_OCID",
    "OCI_IMAGE_OCID",
    "OCI_SSH_PUBLIC_KEY",
)

ALIVE = {"PROVISIONING", "STARTING", "RUNNING", "STOPPING", "STOPPED", "MOVING"}


def say(msg: str) -> None:
    print(msg, flush=True)


def set_output(done: bool) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path and done:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("done=true\n")


def is_capacity_error(err) -> bool:
    # "Out of host capacity." vem como 500 InternalError; a mensagem é lida, nunca
    # impressa.
    return err.status == 500 and "capacity" in (err.message or "").lower()


def run() -> int:
    missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
    if missing:
        say("Faltam segredos: " + ", ".join(missing) + ". Ver docs/oracle-a1.md.")
        return 1

    import oci  # importado aqui para a checagem acima não depender do SDK

    env = os.environ
    config = {
        "tenancy": env["OCI_TENANCY_OCID"].strip(),
        "user": env["OCI_USER_OCID"].strip(),
        "fingerprint": env["OCI_FINGERPRINT"].strip(),
        "key_content": env["OCI_PRIVATE_KEY"].strip() + "\n",
        "region": env["OCI_REGION"].strip(),
    }
    compartment = env["OCI_COMPARTMENT_OCID"].strip()

    try:
        oci.config.validate_config(config)
    except Exception:
        say("Configuração da Oracle inválida (algum segredo está mal copiado).")
        return 1

    compute = oci.core.ComputeClient(config)
    identity = oci.identity.IdentityClient(config)

    existing = compute.list_instances(compartment, display_name=DISPLAY_NAME).data
    if any(inst.lifecycle_state in ALIVE for inst in existing):
        say("A máquina já existe. Nada a fazer.")
        set_output(True)
        return 0

    domains = [ad.name for ad in identity.list_availability_domains(compartment).data]
    if not domains:
        say("Nenhum domínio de disponibilidade visível no compartimento.")
        return 1

    models = oci.core.models
    for index, domain in enumerate(domains, start=1):
        details = models.LaunchInstanceDetails(
            availability_domain=domain,
            compartment_id=compartment,
            display_name=DISPLAY_NAME,
            shape=SHAPE,
            shape_config=models.LaunchInstanceShapeConfigDetails(
                ocpus=OCPUS, memory_in_gbs=MEMORY_GB
            ),
            source_details=models.InstanceSourceViaImageDetails(
                image_id=env["OCI_IMAGE_OCID"].strip(),
                boot_volume_size_in_gbs=BOOT_VOLUME_GB,
            ),
            create_vnic_details=models.CreateVnicDetails(
                subnet_id=env["OCI_SUBNET_OCID"].strip(), assign_public_ip=True
            ),
            metadata={"ssh_authorized_keys": env["OCI_SSH_PUBLIC_KEY"].strip()},
        )
        try:
            compute.launch_instance(details)
        except oci.exceptions.ServiceError as err:
            if is_capacity_error(err):
                say(f"Domínio {index}/{len(domains)}: sem vaga.")
                continue
            if err.status == 429:
                say("A Oracle pediu para esperar (429). Tenta de novo no próximo horário.")
                return 0
            say(f"A Oracle recusou o pedido: HTTP {err.status}, código {err.code}.")
            return 1
        say(f"Máquina criada no domínio {index}/{len(domains)}. O IP está no painel.")
        set_output(True)
        return 0

    say("Sem vaga em nenhum domínio. Tenta de novo no próximo horário.")
    return 0


def main() -> int:
    try:
        return run()
    except Exception as exc:  # o traceback poderia carregar OCID ou resposta da API
        say(f"Erro inesperado ({type(exc).__name__}). Detalhes omitidos de propósito.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
