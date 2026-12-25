# Guia Rápido: Sincronização Gratuita com Google Sheets & Rascunho no Gmail

Este passo é **opcional** (a planilha Excel `.xlsx` e o boletim HTML já funcionam localmente mesmo sem configurar isso).

## Passo 1 — Criar a Planilha Google
1. Acesse o Google Sheets com sua conta Google (`@gmail.com` ou `@embrapa.br`).
2. Crie uma nova planilha chamada **`Radar de Editais — Embrapa Amazônia Ocidental`**.

## Passo 2 — Colar o Apps Script
1. Na planilha, clique em **Extensões → Apps Script**.
2. Apague o código que aparece por padrão e cole todo o conteúdo de [`Code.gs`](./Code.gs).
3. Clique em **Salvar** (ícone de disquete).

## Passo 3 — Definir um Token de Segurança (Recomendado)
1. No menu lateral esquerdo do Apps Script, clique em **Configurações do projeto** (engrenagem).
2. Em **Propriedades do script**, clique em **Adicionar propriedade do script**:
   - **Propriedade:** `CPAA_WEBHOOK_TOKEN`
   - **Valor:** invente uma senha longa (ex.: `cpaa-manaus-2026-xyz987`).
3. Clique em **Salvar propriedades do script**.

## Passo 4 — Publicar como App da Web
1. No canto superior direito, clique em **Implantar → Nova implantação**.
2. Clique na engrenagem ao lado de "Selecionar tipo" e escolha **App da Web**.
3. Configure:
   - **Descrição:** `Webhook Captação Editais CPAA`
   - **Executar como:** `Eu`
   - **Quem pode acessar:** `Qualquer pessoa` *(protegido pelo token secreto acima)*
4. Clique em **Implantar**, autorize o acesso à sua própria planilha e **copie a URL do App da Web** (`https://script.google.com/macros/s/.../exec`).

## Passo 5 — Conectar ao Sistema Local (`.env`)
Abra o arquivo `.env` na pasta principal do projeto e preencha:
```env
GOOGLE_SHEETS_WEBHOOK_URL=https://script.google.com/macros/s/SUA_URL_AQUI/exec
GOOGLE_SHEETS_TOKEN=cpaa-manaus-2026-xyz987
```

Pronto! Da próxima vez que você rodar `executar_radar.command` (ou `captacao_editais run`), todas as 6 abas serão atualizadas automaticamente **sem duplicidade**, e na própria planilha aparecerá o menu **`🌿 Embrapa Editais → Criar Rascunho do Boletim no Gmail`**.
