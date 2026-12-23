import urllib.request
import gzip
import shutil
import xml.etree.ElementTree as ET
import os
import sys
from datetime import datetime, timedelta, timezone


# ==============================
# CONFIGURAÇÃO
# ==============================

EPG_URLS = [
    ("https://epgshare01.online/epgshare01/epg_ripper_BR1.xml.gz", 0),
    ("https://epgshare01.online/epgshare01/epg_ripper_PT1.xml.gz", -3),
    ("https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz", -3),
    ("https://epgshare01.online/epgshare01/epg_ripper_RAKUTEN1.xml.gz", 0),
    ("https://raw.githubusercontent.com/matthuisman/i.mjh.nz/refs/heads/master/PlutoTV/all.xml", 0),
]

CANAL_OFFSETS = {
    "HBO.br": -3,
    "Sony.Movies.Brazil.br": -3,
    "São.Paulo/SP..History.2.HD.br": -3,
    "ESPN.br": -3,
    "ESPN.2.br": -3,
    "São.Paulo/SP..ESPN.3.HD.br": -3,
    "ESPN.5.br": -3,
    "ESPN.6.br": -3,
}


PASTA_TEMP = "epg_temp"
ARQUIVO_FINAL = "epg.xml.gz"   # sai compactado (fica umas 10x menor)


# ==============================
# DOWNLOAD COM PROGRESSO
# ==============================

def baixar_arquivo(url, destino):
    print()
    headers = {"User-Agent": "Mozilla/5.0"}
    request = urllib.request.Request(url, headers=headers)

    with urllib.request.urlopen(request) as response:
        total = response.length
        baixado = 0
        bloco = 8192

        with open(destino, "wb") as f:
            while True:
                buffer = response.read(bloco)
                if not buffer:
                    break

                f.write(buffer)
                baixado += len(buffer)

                if total:
                    porcentagem = (baixado / total) * 100
                    sys.stdout.write(f"\rBaixando {destino}: {porcentagem:.1f}%")
                    sys.stdout.flush()

    print(f"\rSalvo em: {destino}")


# ==============================
# DESCOMPACTAR .gz
# ==============================

def descompactar_gz(arquivo_gz, arquivo_xml):
    print(f"Descompactando: {arquivo_gz}")
    with gzip.open(arquivo_gz, 'rb') as f_in:
        with open(arquivo_xml, 'wb') as f_out:
            shutil.copyfileobj(f_in, f_out)


# ==============================
# AJUSTAR FUSO HORÁRIO
# ==============================

def ajustar_fuso_epg(arquivo_xml, offset_url):
    print(f"Ajustando fuso horário: {arquivo_xml}")

    tree = ET.parse(arquivo_xml)
    root = tree.getroot()

    for programme in root.findall("programme"):
        canal_id = programme.get("channel")

        # Prioridade: canal específico > URL
        offset = CANAL_OFFSETS.get(canal_id, offset_url)

        if offset == 0:
            continue

        for attr in ("start", "stop"):
            valor = programme.get(attr)
            if not valor:
                continue

            data_str = valor[:14]
            dt = datetime.strptime(data_str, "%Y%m%d%H%M%S")
            dt_corrigido = dt + timedelta(hours=offset)

            programme.set(attr, dt_corrigido.strftime("%Y%m%d%H%M%S"))

    tree.write(
        arquivo_xml,
        encoding="utf-8",
        xml_declaration=True
    )


# ==============================
# DEIXAR O GUIA LEVE
# ==============================

# O app só usa o título e a descrição. O resto só deixa o arquivo pesado.
CAMPOS_USADOS = ("title", "desc")


def ler_horario(valor):
    """Horário do XMLTV em UTC (sem fuso escrito = UTC). None se não der pra ler."""
    try:
        partes = valor.split()
        fuso = partes[1] if len(partes) > 1 else "+0000"
        return datetime.strptime(partes[0][:14] + " " + fuso, "%Y%m%d%H%M%S %z")
    except (AttributeError, IndexError, ValueError):
        return None


def enxugar_programa(programme, limite):
    """Tira o que o app não usa. Devolve False se o programa já acabou faz tempo."""
    fim = ler_horario(programme.get("stop"))
    if fim is not None and fim < limite:
        return False

    vistos = set()
    for campo in list(programme):
        if campo.tag not in CAMPOS_USADOS or campo.tag in vistos:
            programme.remove(campo)
        else:
            vistos.add(campo.tag)
            campo.tail = None
            if campo.tag == "desc" and campo.text:
                campo.text = campo.text.strip()[:400]
    programme.text = None
    programme.tail = "\n"
    return True


# ==============================
# JUNTAR XMLTV
# ==============================

def juntar_epg_xml(arquivos_xml, arquivo_saida):
    print()
    tv_final = ET.Element("tv")
    canais_adicionados = set()
    limite = datetime.now(timezone.utc) - timedelta(hours=12)

    for arquivo in arquivos_xml:
        print(f"Processando EPG: {arquivo}")
        tree = ET.parse(arquivo)
        root = tree.getroot()

        for channel in root.findall("channel"):
            channel_id = channel.get("id")
            if channel_id not in canais_adicionados:
                tv_final.append(channel)
                canais_adicionados.add(channel_id)

        for programme in root.findall("programme"):
            if enxugar_programa(programme, limite):
                tv_final.append(programme)

    tree_final = ET.ElementTree(tv_final)

    pasta_saida = os.path.dirname(arquivo_saida)
    if pasta_saida:
        os.makedirs(pasta_saida, exist_ok=True)

    # Grava já compactado em .gz
    with gzip.open(arquivo_saida, "wb", compresslevel=9) as f_out:
        tree_final.write(
            f_out,
            encoding="utf-8",
            xml_declaration=True
        )

    tamanho_mb = os.path.getsize(arquivo_saida) / (1024 * 1024)
    print(f"Tamanho final: {tamanho_mb:.1f} MB")

    print(f"\nEPG FINAL GERADO: {arquivo_saida}")

    if os.path.exists(PASTA_TEMP):
        shutil.rmtree(PASTA_TEMP)
        print("Pasta temporária removida")


# ==============================
# EXECUÇÃO AUTOMÁTICA
# ==============================

def main():
    os.makedirs(PASTA_TEMP, exist_ok=True)
    arquivos_xml = []

    for i, (url, offset) in enumerate(EPG_URLS, start=1):
        nome_base = f"epg_{i}"
        caminho = os.path.join(PASTA_TEMP, nome_base)

        # Se uma fonte falhar, pula ela e continua com as outras
        try:
            if url.endswith(".gz"):
                arquivo_gz = caminho + ".xml.gz"
                arquivo_xml = caminho + ".xml"

                baixar_arquivo(url, arquivo_gz)
                descompactar_gz(arquivo_gz, arquivo_xml)
            else:
                arquivo_xml = caminho + ".xml"
                baixar_arquivo(url, arquivo_xml)

            ajustar_fuso_epg(arquivo_xml, offset)
            arquivos_xml.append(arquivo_xml)
        except Exception as erro:
            print(f"\nFALHOU, pulando esta fonte: {url}\n  Motivo: {erro}")

    if not arquivos_xml:
        print("Nenhuma fonte funcionou, o EPG não foi gerado.")
        sys.exit(1)

    juntar_epg_xml(arquivos_xml, ARQUIVO_FINAL)


main()
