# Sistema Local de Captação de Editais — Embrapa Amazônia Ocidental (Manaus/AM)

Sistema gratuito, local e automatizável para monitorar, deduplicar, classificar e priorizar editais **nacionais, internacionais e regionais (AM / ZFM)** voltados a **pesquisadores da Embrapa Amazônia Ocidental (CPAA)** — com foco especial em **não perder nenhum edital ≥ R$ 1 milhão**.

---

## Principais Diferenciais

- **Cobertura ampliada (30+ fontes configuradas):** além das APIs oficiais **EU Funding & Tenders / Horizon Europe** e **Grants.gov EUA**, **CNPq**, **FINEP**, **CONFAP**, **Fundo Amazônia/BNDES**, **Fundo Clima/BNDES**, **EMBRAPII**, **CAPES**, **MMA**, **MDA**, **MAPA**, **MCTI**, **FAPEAM**, **CAPDA/SUFRAMA**, **IDESAM/PPBio**, **SUDAM**, **GIZ/IKI**, **Belmont Forum**, **GEF**, **FAO** e **Serrapilheira**, também consulta a API pública do **PAP / MCTI** (redundância para 29 agências nacionais e estaduais, com descarte automático das FAPs fora do escopo AM).
- **Painel Interativo Radar CPAA (`output/painel_editais.html`):** 100% estático (funciona localmente e no **GitHub Pages** a custo zero), com:
  - **Linha do tempo interativa dos próximos 30 dias** (filtro por janela de prazo);
  - **Match 0–100 explicável por linha de pesquisa da CPAA** (Tema `/50`, Elegibilidade `/30`, Prazo `/10`, Valor `/10`);
  - **Modal de detalhes completo** com enquadramento, fontes consultadas e link de PDF;
  - **Lembrete de agenda (`.ics`)** com aviso 7 dias antes do encerramento;
  - **Favoritos (`⭐ Salvos`)**, **Comparador lado a lado (até 4 editais)**, **Exportação CSV**, **Copiar link da busca** e **Copiar para Gmail**.
- **Recorte rigoroso Manaus / Amazônia Ocidental:** bloqueia automaticamente FAPs de outros estados (FAPERO, FAPESPA, FAPEAC, FAPESP, FAPERJ etc.) — *exceto* chamadas nacionais ou em rede com adesão da FAPEAM/CONFAP/Amazônia+10/SUFRAMA — e descarta editais exclusivos para alunos/intercâmbio de graduação.
- **Regra anti-perda para editais ≥ R$ 1 milhão:** valores em R$, EUR e USD são convertidos para BRL. Qualquer edital **≥ R$ 1M** recebe o selo **`🚨 PRIORIDADE ≥ R$ 1M`**, aba dedicada no Excel/Google Sheets e alerta no topo do e-mail. Chamadas de grandes agências sem orçamento explícito ou com elegibilidade duvidosa vão para a aba **`Revisao Alto Valor`** (nunca são descartadas silenciosamente).
- **Zero duplicidade e memória histórica (SQLite):** deduplicação em 3 níveis (URL canônica + código oficial normalizado + similaridade de título), detectando automaticamente editais **`NOVO`**, **`PRORROGADO`**, **`ATUALIZADO`** e **`ENCERRADO`**.
- **Custo zero:** roda localmente no macOS usando **apenas Python 3.9+ (biblioteca padrão)** + sua chave gratuita **`GEMINI_API_KEY`** (`gemini-2.5-flash` com controle automático de taxa e cache em SQLite) + sincronização opcional gratuita com **Google Sheets** via Apps Script.
- **7 categorias especializadas para pesquisadores:**
  1. Fomento à Pesquisa Científica e Tecnológica (Projetos)
  2. Cooperação Internacional Bilateral e Multilateral
  3. PD&I Cooperativo, Inovação Aberta e Parcerias com Empresas
  4. Infraestrutura de Pesquisa e Grandes Equipamentos
  5. Formação Avançada, Mobilidade de Pesquisadores e Eventos Científicos
  6. Bolsas de Produtividade, Atração de Talentos e Pós-Graduação/Extensão
  7. Difusão Científica, Publicação e Propriedade Intelectual

---

## Como Começar (3 Passos)

### 1. Configurar sua chave gratuita do Gemini
Copie `.env.example` para `.env` e cole sua chave gratuita do [Google AI Studio](https://aistudio.google.com/apikey):
```bash
cp .env.example .env
```
Edite `.env`:
```env
GEMINI_API_KEY=AIza...
```

### 2. Executar
- **Pelo Finder (mais fácil):** dê duplo clique em **`executar_radar.command`**. Ele roda a coleta, gera a planilha e o boletim e abre os resultados automaticamente.
- **Pelo Terminal:**
  ```bash
  PYTHONPATH=src python3 -m captacao_editais run
  ```
- **Com busca extra via Gemini Google Search Grounding (opcional):**
  ```bash
  PYTHONPATH=src python3 -m captacao_editais run --with-discovery
  ```

### 3. Ver os resultados (pasta `output/`)
- `output/editais_embrapa_amazonia_ocidental.xlsx` — **Planilha Excel com 6 abas** (`Resumo & Alertas`, `PRIORIDADE >= 1M`, `Todos Abertos`, `Por Categoria`, `Revisao Alto Valor`, `Encerrados`), com filtros, cores de alerta e links clicáveis.
- `output/painel_editais.html` — **Painel/boletim interativo** com busca, filtros por agência/parceria e botão para copiar em HTML limpo no Gmail.
- `output/boletim_email.md` — Versão estruturada em Markdown.
- `output/editais_abertos.csv` — Planilha simples UTF-8 (ponto e vírgula).
- `output/historico/` — Cópias datadas automaticamente.

---

## Outros Comandos Úteis

```bash
# Diagnóstico do ambiente (Python, chave Gemini, pacotes opcionais)
PYTHONPATH=src python3 -m captacao_editais doctor

# Listar todas as 26 fontes configuradas
PYTHONPATH=src python3 -m captacao_editais sources

# Rodar apenas algumas fontes específicas
PYTHONPATH=src python3 -m captacao_editais run --source finep_chamadas,fapeam_editais,confap_editais

# Regerar Excel e boletins sem coletar novamente
PYTHONPATH=src python3 -m captacao_editais export

# Rodar sem IA (apenas regras determinísticas)
PYTHONPATH=src python3 -m captacao_editais run --no-ai
```

---

## Publicação Gratuita no GitHub Pages + GitHub Actions

O workflow `.github/workflows/radar.yml` executa a coleta automaticamente toda **segunda e quinta-feira às 06:30 BRT** (e também manualmente pela aba **Actions**) e publica o painel no **GitHub Pages**:

1. Crie um repositório no GitHub e envie este projeto (`git push`).
2. Em **Settings → Secrets and variables → Actions**, adicione `GEMINI_API_KEY` (e opcionalmente `GEMINI_MODEL`).
3. Em **Settings → Pages**, em *Build and deployment → Source*, selecione **GitHub Actions**.
4. Na aba **Actions**, clique em **Radar de Editais — Embrapa Amazônia Ocidental (GitHub Pages)** → **Run workflow** para publicar a primeira versão.

*(O `.gitignore` já protege `.env`, `data/*.db`, `data/pdf_cache/` e `output/` para que nenhuma chave ou dado local seja enviado ao repositório.)*

## Agendamento Automático no Mac (Opcional)

Para rodar automaticamente toda **segunda e quinta-feira às 07:30**:
```bash
./instalar_agendamento_mac.sh
```
Para desativar:
```bash
./remover_agendamento_mac.sh
```

## Pacotes Opcionais (`.venv`)

O sistema funciona 100% sem instalar nada. Se quiser leitura ainda melhor de PDFs (`pypdf`), HTML (`beautifulsoup4`), Excel (`openpyxl`) e certificados SSL (`certifi`), execute:
```bash
./setup_venv.sh
```

## Sincronização com Google Sheets e Rascunho no Gmail

Siga o passo a passo de 5 minutos em [`google_workspace/GUIA_GOOGLE_SHEETS.md`](./google_workspace/GUIA_GOOGLE_SHEETS.md).

## Estrutura de Pastas

```text
captacao-editais-cpaa/
├── config/
│   ├── settings.json               # Câmbio, limiar R$ 1M, prazos, rate-limit Gemini
│   ├── embrapa_cpaa_profile.json   # Perfil Manaus/AM, temas, exclusão FAPs/graduação
│   └── sources.json                # 26 fontes (APIs, nacionais, AM/ZFM, internacionais)
├── src/captacao_editais/           # Núcleo Python 3.9+ (100% compatível com stdlib)
├── google_workspace/               # Apps Script (Code.gs) + guia Google Sheets/Gmail
├── tests/                          # Testes unitários e integração offline
├── executar_radar.command          # Atalho de duplo clique no macOS
├── instalar_agendamento_mac.sh     # Agenda seg/qui 07:30 via launchd
└── setup_venv.sh                   # Instalação opcional de melhorias
```
