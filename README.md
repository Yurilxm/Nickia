# Nickia

Sistema local de síntese de voz com clonagem para narração de vídeos de loja.
Roda 100% offline no Windows, sem APIs pagas, sem mensalidade, sem Docker, sem banco de dados.

Feito para uso direto, sem depender de terminal: a pessoa digita o texto,
gera o áudio com a própria voz, edita junto do vídeo e baixa o resultado.
Tudo pelo navegador.

**Novidades v0.3+:** PWA instalável (funciona offline), múltiplas vozes por narração, atalhos de teclado.

---

## O que faz

1. **Gera narração** - texto em voz clonada, português brasileiro (WAV + MP3)
2. **Edita vídeo** - subir vídeo da loja, escolher narração, cortar, ajustar modo de encaixe
3. **Voz de referência** - cadastro por upload de qualquer formato (WhatsApp, gravador, MP4)
4. **Dicionário de pronúncia** - corrige palavras que o modelo fala errado (ex.: `leggings` -> `leguins`)
5. **Histórico** - tudo que foi gerado fica disponível para reuso, com nome, player e download

---

## Requisitos

- Windows 10/11
- Python 3.10 (instalado automaticamente pelo `install.ps1` se não existir)
- FFmpeg (instalado automaticamente)
- ~5 GB livres em disco (modelo + venv + áudios)
- 16 GB de RAM recomendado

Não precisa de GPU. O sistema roda na CPU. Ryzen 5 8600G ou superior dá conta.

---

## Configuração Avançada (Opcional)

O sistema detecta automaticamente a memória disponível e ajusta workers, mas você pode configurar via variáveis de ambiente no `.env`:

| Variável | Padrão | Descrição |
|----------|--------|-----------|
| `NICKIA_MAX_WORKERS` | 1 | Máximo de workers de geração concorrentes |
| `NICKIA_MIN_WORKERS` | 1 | Mínimo de workers para fallback em caso de OOM |
| `NICKIA_THREADS` | (auto) | Threads CPU para PyTorch (ex: 4, 8, 16) |

**Exemplo para máquina com 32 GB RAM:**
```ini
NICKIA_MAX_WORKERS=2
NICKIA_MIN_WORKERS=1
NICKIA_THREADS=8
```

**Comportamento de Fallback Automático:**
- Se um worker falhar por falta de memória (OOM), o sistema reduz workers em 1 e tenta novamente
- Continua reduzendo até `MIN_WORKERS`
- Isso permite rodar em máquinas com menos RAM sem travar

---

## Instalação

Em um PowerShell, na pasta onde você quer o projeto:

    git clone https://github.com/Yurilxm/Nickia.git Nickia
    cd Nickia
    powershell -ExecutionPolicy Bypass -File scripts\install.ps1

O instalador vai:

- Verificar/instalar Python 3.10
- Verificar/instalar FFmpeg
- Criar o venv e instalar as dependências
- Baixar o modelo de voz (~2 GB, uma vez só)
- Criar um atalho **Nickia** no Desktop

---

## Uso no dia a dia

Duplo clique no atalho **Nickia** do Desktop. O navegador abre sozinho em `http://localhost:8000`.

Para fechar, feche a janela preta (o servidor).

### PWA — Instalação e uso offline

A partir da v0.3, o Nickia é um **Progressive Web App**:

- **Instalável**: no Chrome/Edge, clique no ícone de instalação na barra de endereço ou no menu → "Instalar Nickia"
- **Offline**: abre sem internet depois da primeira carga (cache via Service Worker)
- **Atalhos no app instalado**: "Gerar Narração" e "Editar Vídeo" direto do menu do app

O Service Worker faz **Cache First** para CSS/JS/ícones e **Network First** para APIs e HTML, garantindo que a interface abra instantaneamente mesmo offline.

### Fluxo recomendado

**1. Cadastrar a voz (uma vez só)**

- Aba **Gerar áudio** -> expandir **Cadastrar uma nova voz**
- Nome curto (`mae`) + arquivo de áudio limpo (10-20 s, sem música, sem eco)
- Clica em **Enviar voz**

**2. Gerar uma narração**

- Aba **Gerar áudio** -> digitar o texto -> escolher a voz -> **Gerar narração**
- Ao terminar, o áudio aparece com player, download e opção **Gerar outra versão**

**Múltiplas vozes (avançado)**: expanda "Múltiplas vozes" e adicione segmentos com vozes diferentes.
Ex.: locutor (voz padrão) + cliente (outra voz). Deixe a voz em "(voz padrão)" para usar a voz principal selecionada acima.

**3. Editar o vídeo**

- Aba **Editar vídeo** -> escolher o vídeo da loja -> escolher a narração
- Ajustar o **trecho do áudio** e o **trecho do vídeo** arrastando os handles nas trilhas
- Escolher **como encaixar** (áudio normal / repetir / ajustar vídeo ao áudio)
- Ajustar volume do som original do vídeo (0% = mudo)
- **Gerar vídeo** -> baixar

---

### Atalhos de teclado

| Atalho | Ação |
|--------|------|
| `Espaço` | Play/Pause no áudio do histórico ou resultado (fora de inputs) |
| `Delete` | Apaga item do histórico focado/hover |
| `Ctrl+Enter` | Gera narração (se estiver na aba Áudio com texto preenchido) |

---

## Estrutura

    Nickia/
    |-- app/           Backend FastAPI (rotas, jobs em memória)
    |-- engine/        Interface TTSEngine + implementação Chatterbox
    |-- text/          Normalização, split de frases, pronúncia
    |-- audio/         Concatenação, conversão MP3, composição de vídeo
    |-- web/           Interface (HTML + CSS + JS puro)
    |   |-- manifest.json          PWA manifest
    |   |-- sw.js                  Service Worker (offline)
    |   `-- static/icons/          Ícones PWA (72–512px)
    |-- data/
    |   |-- voices/    Audios de referência (NÃO versionado)
    |   |-- output/    Audios/vídeos gerados (NÃO versionado)
    |   |-- texto.txt
    |   `-- pronunciation.json
    |-- scripts/       Instalação, teste manual, smoke tests
    |-- tests/         Suíte pytest (69 testes)
    `-- config.py      Configurações centrais

---

## Testes

    python -m pytest tests/ -v

Cobrem: normalização de texto, pronúncia, split, concat, conversão MP3,
jobs, API FastAPI, composição de vídeo (5 modos + trims),
**worker fallback OOM, configuração via env vars, otimizações de memória**.

Total: **69 testes** (59 passed, 10 skipped sem FFmpeg).

---

## Segurança

- Validação de `voice` em `/generate` via regex (`_SAFE_ID`) impedindo path traversal
- `/outputs/{filename}` resolve o caminho e usa `Path.relative_to()` para bloquear `../`
- Escrita atômica do `index.json` (arquivo temporário + `os.replace`) evitando corrupção em escrita concorrente
- Limpeza periódica de diretórios temporários órfãos (`_job_*`) em `cleanup_old()`
- **Worker Manager com fallback OOM** - detecção automática e retry com menos workers

## Health Check

`GET /health` retorna status detalhado incluindo workers:

```json
{
  "status": "ok",
  "checks": {
    "engine_loaded": true,
    "ffmpeg": true,
    "disk_free_mb": 12345,
    "output_dir_writable": true,
    "workers": {
      "current_workers": 1,
      "max_workers": 2,
      "min_workers": 1,
      "oom_count": 0,
      "last_oom_time": 0.0
    }
  }
}
```

---

## Tecnologias

| Camada       | Stack                                       |
|--------------|---------------------------------------------|
| Motor de voz | Chatterbox Multilingual PT-BR (MIT)         |
| Backend      | FastAPI + Uvicorn                           |
| Inferência   | PyTorch 2.11 (CPU)                          |
| Áudio/Vídeo  | FFmpeg                                      |
| Frontend     | HTML + CSS + JavaScript (ES modules, sem framework) |
| Testes       | pytest                                      |
| Validação    | Pydantic v2 (Annotated + StringConstraints) |

---

## Privacidade

Os áudios de referência e os arquivos gerados ficam apenas no computador local.
Nada é enviado para servidores externos após o download inicial do modelo.
O sistema não remove a marca d'água PerTh do Chatterbox.

---

## Licença

Modelo Chatterbox: MIT (Resemble AI).
Código do Nickia: uso pessoal.
