# Servidor grátis na Oracle (Arm A1)

A Oracle Cloud Always Free inclui uma VM Arm `VM.Standard.A1.Flex` de até 4 OCPU e
24 GB, sem custo. Aqui pedimos **2 OCPU e 12 GB**, metade da cota. Em São Paulo ela
quase nunca tem vaga: o pedido volta "Out of host capacity". O workflow
[`oracle-a1.yml`](../.github/workflows/oracle-a1.yml) repete o pedido a cada 10
minutos até conseguir e se desliga sozinho depois.

Este documento é o que **você** faz: a conta, a chave e os segredos. Ninguém além
de você digita credencial. Depois que a máquina existir, siga o
[`deploy.md`](deploy.md) a partir do passo 2.

## Antes de começar: o que pode dar errado

- **A região inicial não muda depois.** Escolha `Brazil East (Sao Paulo)` no
  cadastro. É nela que a cota grátis vale, e é onde a LGPD não vira transferência
  internacional.
- **Conta só Free Tier tem a pior fila.** Muita gente só consegue a A1 depois de
  converter a conta para *Pay As You Go*. Os recursos Always Free continuam sem
  custo, mas daí em diante o que não for grátis é cobrado no cartão. Se fizer isso,
  crie um alerta de orçamento (Billing → Budgets) de R$ 1.
- **A Oracle recolhe máquina ociosa** de conta Free Tier: CPU, rede e memória
  baixas por 7 dias seguidos podem levar à parada da instância. Um app de uso
  pessoal fica perto desse limite. Converter para Pay As You Go também tira essa
  regra.
- **O log do workflow é público**, como o repositório. O script nunca imprime o
  que vem da Oracle, e o GitHub mascara os segredos. Mesmo assim, não rode o
  workflow com debug ligado e não edite o script para "ver a resposta".

## 1. Na Oracle

1. **Rede.** Menu → Networking → Virtual Cloud Networks → *Start VCN Wizard* →
   *Create VCN with Internet Connectivity*. Aceite o resto. Abra a VCN criada →
   *Subnets* → a **pública** → copie o OCID. Esse é o `OCI_SUBNET_OCID`.
2. **Portas.** Ainda na subnet pública → *Security Lists* → a padrão → *Add
   Ingress Rules*: origem `0.0.0.0/0`, TCP, porta `80`; outra para `443`; e, se
   quiser HTTP/3, UDP `443`. O SSH (22) já vem aberto.
3. **Imagem.** Use *Canonical Ubuntu 24.04*, a versão **aarch64**. O OCID dela em
   São Paulo está na lista de imagens da Oracle (docs.oracle.com → *Images* →
   Canonical Ubuntu 24.04 → linha `sa-saopaulo-1`), ou em Compute → *Create
   instance* → *Change image*, onde aparece o OCID da selecionada. Esse é o
   `OCI_IMAGE_OCID`. Não crie a instância por ali: o workflow cria.
4. **Compartimento.** Pode usar a raiz: o OCID do compartimento raiz é o próprio
   tenancy (Perfil → *Tenancy* → OCID). Esse é o `OCI_COMPARTMENT_OCID`.
5. **Chave de API.** Perfil → *My profile* → *API keys* → *Add API key* →
   *Generate API key pair* → **baixe a chave privada** → *Add*. A tela seguinte
   mostra um trecho de configuração com `user`, `fingerprint`, `tenancy` e
   `region`. Copie os quatro.

## 2. No seu PC

Gere a chave SSH com que você vai entrar na máquina:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/oracle_financas
```

A parte **pública** (`~/.ssh/oracle_financas.pub`) vai para o GitHub. A privada
não sai do seu PC.

## 3. No GitHub

Repositório → *Settings* → *Secrets and variables* → *Actions*.

Aba **Secrets**, botão *New repository secret*, um por linha:

| Nome | Valor |
|---|---|
| `OCI_TENANCY_OCID` | `tenancy` do trecho de configuração (`ocid1.tenancy...`) |
| `OCI_USER_OCID` | `user` do trecho (`ocid1.user...`) |
| `OCI_FINGERPRINT` | `fingerprint` do trecho (`aa:bb:...`) |
| `OCI_PRIVATE_KEY` | o arquivo `.pem` baixado, inteiro, com as linhas `BEGIN` e `END` |
| `OCI_REGION` | `sa-saopaulo-1` |
| `OCI_COMPARTMENT_OCID` | passo 1.4 |
| `OCI_SUBNET_OCID` | passo 1.1 |
| `OCI_IMAGE_OCID` | passo 1.3 |
| `OCI_SSH_PUBLIC_KEY` | o conteúdo de `oracle_financas.pub`, uma linha |

Aba **Variables**, *New repository variable*: `OCI_LAUNCH_ENABLED` = `true`. Sem
ela o workflow não faz nada.

O workflow só roda a partir do `master`: precisa estar mergeado. Para testar sem
esperar o horário: *Actions* → *Oracle A1* → *Run workflow*.

## 4. Lendo o resultado

Cada execução escreve uma destas linhas:

- `Domínio 1/1: sem vaga.` e `Sem vaga em nenhum domínio.` — o normal. Ele tenta
  de novo em 10 minutos. Pode levar horas ou dias.
- `A Oracle pediu para esperar (429).` — a Oracle limitou as chamadas. Também
  tenta de novo sozinho.
- `Faltam segredos: ...` — falta um da tabela, com o nome exato.
- `A Oracle recusou o pedido: HTTP 401, código NotAuthenticated.` — a chave, o
  fingerprint ou um OCID está mal copiado. `HTTP 404` costuma ser OCID de
  subnet ou imagem de outra região. `LimitExceeded` quer dizer que a cota A1 já
  está em uso (outra instância).
- `Máquina criada...` ou `A máquina já existe.` — pronto. O workflow se desliga.

O IP público aparece em Compute → *Instances* → `organizador-financeiro`.

## 5. Depois de criada

1. **Apague a chave de API** na Oracle (*My profile* → *API keys* → excluir) e os
   segredos `OCI_*` no GitHub. Ela dá acesso de administrador à conta inteira, e
   não tem mais uso.
2. Apague a variável `OCI_LAUNCH_ENABLED`.
3. Entre na máquina: `ssh -i ~/.ssh/oracle_financas ubuntu@IP`.
4. **Firewall da imagem.** As imagens Ubuntu da Oracle vêm com regras de
   `iptables` que recusam tudo menos a porta 22, além das regras da Oracle no
   painel. Libere 80 e 443 antes de seguir:

   ```bash
   sudo iptables -I INPUT 6 -p tcp -m state --state NEW --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -p tcp -m state --state NEW --dport 443 -j ACCEPT
   sudo iptables -I INPUT 6 -p udp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```

   Confira com `sudo iptables -L INPUT --line-numbers`: as três `ACCEPT` precisam
   vir antes da linha `REJECT`. Com isso no lugar, **pule o `ufw`** do
   `deploy.md`: dois firewalls na mesma máquina confundem mais do que protegem.
5. Siga o [`deploy.md`](deploy.md) a partir do passo 2. A máquina é Arm (arm64), e
   o app roda nela sem mudança: ver "Servidor Arm" lá.

## Desligar o workflow antes da hora

Qualquer um destes basta:

- apagar a variável `OCI_LAUNCH_ENABLED` (ou trocar por `false`);
- *Actions* → *Oracle A1* → menu `...` → *Disable workflow*.

O GitHub também desliga sozinho o agendamento de repositório público que fica 60
dias sem commit.
