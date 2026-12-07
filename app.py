"""LeadFlow: busca empresas sem site (ou com site ruim) no Google Maps.

Rode: python app.py e abra http://127.0.0.1:8000
Toda a lógica vive no pacote `leadflow/`; veja AGENTS.md e docs/ARQUITETURA.md.
"""
from leadflow.servidor import main

if __name__ == "__main__":
    main()
