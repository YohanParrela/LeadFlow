"""Guardrails automáticos de arquitetura, zero dependências externas, estáticos, docs e n8n."""
import ast
import json
import re
import sys
import unittest
from pathlib import Path

from leadflow import config
from leadflow.http.base import ESTATICOS, ServidorLocal
from leadflow.http.painel import Handler

RAIZ = config.PASTA


class TesteArquitetura(unittest.TestCase):
    def test_apenas_stdlib_no_backend(self):
        permitidos = set(sys.stdlib_module_names) | {"leadflow"}
        arquivos = [RAIZ / "app.py", *sorted((RAIZ / "leadflow").rglob("*.py"))]
        self.assertGreater(len(arquivos), 10)
        for caminho in arquivos:
            arvore = ast.parse(caminho.read_text(encoding="utf-8"), filename=str(caminho))
            for no in ast.walk(arvore):
                if isinstance(no, ast.Import):
                    for alias in no.names:
                        topo = alias.name.split(".", 1)[0]
                        self.assertIn(topo, permitidos, f"Import externo '{topo}' em {caminho.relative_to(RAIZ)}")
                elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
                    topo = no.module.split(".", 1)[0]
                    self.assertIn(topo, permitidos, f"Import externo '{topo}' em {caminho.relative_to(RAIZ)}")

    def test_app_py_e_entrypoint_fino(self):
        app_py = RAIZ / "app.py"
        texto = app_py.read_text(encoding="utf-8")
        linhas = texto.splitlines()
        self.assertLess(len(linhas), 50, "app.py deve permanecer apenas um entrypoint fino.")
        self.assertIn("leadflow.servidor", texto)

    def test_estaticos_sincronizados_com_disco_e_index_html(self):
        pasta_static = RAIZ / "static"
        for rel in ESTATICOS:
            self.assertTrue((pasta_static / rel).is_file(), f"Arquivo ausente em static/: {rel}")

        no_disco = {
            p.relative_to(pasta_static).as_posix()
            for p in pasta_static.rglob("*")
            if p.is_file() and p.suffix in {".css", ".js"}
        }
        self.assertEqual(no_disco, set(ESTATICOS), "static/ e leadflow.http.base.ESTATICOS devem ser idênticos.")

        html = (RAIZ / "index.html").read_text(encoding="utf-8")
        referenciados = set(re.findall(r'(?:href|src)="/static/([^"]+)"', html))
        self.assertEqual(referenciados, set(ESTATICOS), "index.html e ESTATICOS devem referenciar os mesmos assets.")

    def test_segmentos_de_busca_sem_repeticao_e_normalizados(self):
        js = (RAIZ / "static" / "js" / "core.js").read_text(encoding="utf-8")
        bloco = re.search(r"const SEGMENTOS = \[(.*?)\];", js, re.S)
        self.assertIsNotNone(bloco, "core.js deve definir const SEGMENTOS = [...]")
        segmentos = re.findall(r'"([^"]+)"', bloco.group(1))
        self.assertEqual(len(segmentos), len(set(segmentos)), "Segmento repetido em SEGMENTOS.")
        for s in segmentos:
            # A busca grava o texto exato em buscas/leads; o campo "Outros" normaliza para minúsculas.
            self.assertEqual(s, s.strip().lower(), f"Segmento fora do padrão: {s!r}")
        for original in ("dentista", "advogado", "móveis planejados"):
            self.assertIn(original, segmentos, "Não remova/renomeie segmentos antigos: o histórico de buscas usa o texto.")

    def test_docs_e_ponteiros_multi_ia_consistentes(self):
        agents = (RAIZ / "AGENTS.md").read_text(encoding="utf-8")
        referenciados = set(re.findall(r"docs/([A-Z0-9_]+\.md)", agents))
        em_disco = {p.name for p in (RAIZ / "docs").glob("*.md")}
        self.assertTrue(em_disco, "Pasta docs/ não pode estar vazia.")
        self.assertEqual(referenciados, em_disco, "Todo doc em docs/ deve estar no roteador de AGENTS.md (e existir).")

        for ponteiro in ("CLAUDE.md", ".github/copilot-instructions.md", ".cursor/rules/leadflow.mdc"):
            caminho = RAIZ / ponteiro
            self.assertTrue(caminho.is_file(), f"Ponteiro multi-IA ausente: {ponteiro}")
            self.assertIn("AGENTS.md", caminho.read_text(encoding="utf-8"), f"{ponteiro} deve apontar para AGENTS.md")

    def test_disparo_n8n_nunca_faz_retry_no_envio(self):
        fluxo = json.loads((RAIZ / "n8n" / "disparo.json").read_text(encoding="utf-8"))
        nos = {n["name"]: n for n in fluxo["nodes"]}
        for nome in ("Enviar mensagem", "Enviar áudio de voz", "Preparar áudio", "Pedir lead ao LeadFlow"):
            self.assertIn(nome, nos, f"Nó '{nome}' não encontrado em n8n/disparo.json")
            self.assertIs(nos[nome].get("retryOnFail"), False, f"Nó '{nome}' deve manter retryOnFail=False")

    def test_gitignore_protege_dados_locais_e_versiona_docs(self):
        linhas = {l.strip() for l in (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()}
        for protegido in ("dados/", ".env", "leads.db", "audios/", "backups/"):
            self.assertIn(protegido, linhas, f".gitignore deve ignorar {protegido}")
        for versionado in ("CLAUDE.md", "docs/"):
            self.assertNotIn(versionado, linhas, f".gitignore não deve ignorar {versionado}")

    def test_servidor_local_impede_duas_instancias_na_mesma_porta(self):
        with ServidorLocal(("127.0.0.1", 0), Handler) as primeiro:
            porta = primeiro.server_address[1]
            with self.assertRaises(OSError):
                ServidorLocal(("127.0.0.1", porta), Handler)
        # Após fechar o primeiro, a mesma porta volta a poder ser aberta normalmente.
        with ServidorLocal(("127.0.0.1", porta), Handler) as segundo:
            self.assertEqual(segundo.server_address[1], porta)


if __name__ == "__main__":
    unittest.main()
