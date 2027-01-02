#!/usr/bin/env python3
"""image_tools.py - ferramentas de imagem para leitura paleografica de assentos.

Usa Pillow (PIL). Serve para tratar fotogramas de livros paroquiais / notariais /
Inquisicao baixados de arquivos digitais (DigitArq, FamilySearch, ADs, etc.) e
deixar a tinta esmaecida legivel para transcricao manual ou OCR.

Funcoes / sub-comandos:
  download     baixa um fileId do DigitArq (dissemination) ou um URL qualquer
  crop         recorta uma regiao (caixa relativa 0..1) e aplica zoom
  folio        recorta o canto superior-direito (onde costuma estar o numero do folio)
  enhance      grayscale + autocontrast (+ threshold opcional) para tinta fraca
  split        divide uma abertura de duas paginas em "left" / "right"

Caixa relativa (box_rel): (esquerda, topo, direita, baixo) em fracao 0..1 do
tamanho da imagem. Ex.: "0,0,0.5,1" = metade esquerda.

Nunca sobrescreve: destino existente e recusado sem --force, e a saida igual a
propria entrada e recusada sempre (o original nao e trocado pelo derivado). Sem
-o, o nome sai da entrada: `enhance 117.jpg` grava `117_realce.png` na pasta de
onde se roda; `download --file-id 117` grava `117.jpg` (`thumb_117.jpg` com
--thumb); `download --url` exige -o.

NB: o codigo-fonte e ASCII de proposito (sem acentos); os dados/ficheiros tratados
nao tem qualquer ligacao a uma pessoa ou familia especifica.

Exemplos:
    python image_tools.py download --file-id 12345
    python image_tools.py download --url https://exemplo/arquivo.jpg -o folio.jpg
    python image_tools.py enhance entrada.jpg --threshold 135 --zoom 6 -o saida.png
    python image_tools.py crop entrada.jpg --box 0.1,0.2,0.6,0.45 --zoom 4 -o trecho.png
    python image_tools.py folio entrada.jpg --zoom 8 -o numero.png
    python image_tools.py split abertura.jpg --side right -o pagina_dir.png
"""
from __future__ import annotations

import argparse
import io
import os
import secrets
import sys
from typing import Optional, Tuple

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - mensagem amigavel
    sys.stderr.write(
        "Pillow nao esta instalado. Instale com:  pip install Pillow\n"
    )
    raise

# urllib e da biblioteca-padrao; so e usado no sub-comando 'download'.
import http.client
import urllib.request

# DigitArq / Torre do Tombo: endpoint de imagem em alta resolucao (sem login).
DIGITARQ_DISSEMINATION = "https://digitarq.arquivos.pt/rdigital/dissemination?fileId={fid}"
DIGITARQ_THUMB = "https://digitarq.arquivos.pt/rdigital/thumb?fileId={fid}"

# User-Agent neutro: alguns arquivos recusam o default do urllib.
_USER_AGENT = "ancestry-research-skill/1.0 (+image_tools.py)"

BoxRel = Tuple[float, float, float, float]


# --------------------------------------------------------------------------- #
# Utilitarios                                                                  #
# --------------------------------------------------------------------------- #

def _eprint(msg: str) -> None:
    sys.stderr.write(msg.rstrip("\n") + "\n")


def parse_box(text: str) -> BoxRel:
    """Converte "l,t,r,b" (fracoes 0..1) numa tupla validada.

    Aceita espacos. Garante 0 <= l < r <= 1 e 0 <= t < b <= 1.
    """
    parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip() != ""]
    if len(parts) != 4:
        raise ValueError(
            "box precisa de 4 valores 'esq,topo,dir,baixo' (fracoes 0..1), "
            "ex.: 0.1,0.2,0.6,0.45"
        )
    try:
        l, t, r, b = (float(p) for p in parts)
    except ValueError as exc:
        raise ValueError("box: todos os valores tem de ser numeros") from exc
    box = (l, t, r, b)
    for v in box:
        if not (0.0 <= v <= 1.0):
            raise ValueError("box: cada valor tem de estar entre 0 e 1")
    if not (l < r):
        raise ValueError("box: esquerda tem de ser menor que direita")
    if not (t < b):
        raise ValueError("box: topo tem de ser menor que baixo")
    return box


def load_image(img: "Image.Image | str") -> "Image.Image":
    """Aceita um caminho ou um objeto Image e devolve um Image carregado.

    Faz .load() para nao deixar o ficheiro aberto e aplica a orientacao EXIF.
    """
    if isinstance(img, Image.Image):
        im = img
    else:
        im = Image.open(img)
        im.load()
    # Respeita a rotacao gravada no EXIF (fotos de telemovel/scanner).
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:  # EXIF partido nao deve derrubar o pipeline
        pass
    return im


def _mesmo_ficheiro(a: str, b: str) -> bool:
    if os.path.exists(a) and os.path.exists(b):
        try:
            return os.path.samefile(a, b)
        except OSError:
            pass
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _checar_saida(out: str, force: bool = False, entrada: Optional[str] = None) -> None:
    """Recusa gravar por cima da propria entrada (sempre, mesmo com --force) e por
    cima de um ficheiro existente sem --force. FileExistsError e OSError: o main()
    mostra "ERRO:" e sai com 2."""
    if entrada is not None and _mesmo_ficheiro(out, entrada):
        raise ValueError("a saida '%s' e a propria entrada; escolha outro nome (o original "
                         "nunca e trocado pelo derivado)" % out)
    if os.path.lexists(out) and not force:
        raise FileExistsError("'%s' ja existe. Use --force para sobrescrever." % out)


def _modo_compativel(im: "Image.Image", ext: str) -> "Image.Image":
    """Converte para um modo que o formato de destino aceita: PNG nao grava CMYK, e
    JPEG nao grava 16 bits nem alfa. Antes, `crop`, `folio` e `split` de um JPEG CMYK
    ou de um TIFF de 16 bits morriam com "cannot write mode"."""
    if ext in (".jpg", ".jpeg"):
        if im.mode.startswith("I;16"):
            # 16 bits (0..65535) para 8 bits: a faixa e conhecida.
            return im.convert("I").point(lambda p: p * (1 / 256)).convert("L")
        if im.mode in ("I", "F"):
            # 32 bits inteiros ou ponto flutuante: a faixa nao e fixa (um TIFF float
            # vem muitas vezes entre 0 e 1). Estica a faixa REAL da imagem para 0..255;
            # dividir por 256 deixava quase tudo preto.
            baixo, alto = im.getextrema()
            escala = 255.0 / (alto - baixo) if alto > baixo else 0.0
            return im.convert("F").point(lambda p: (p - baixo) * escala).convert("L")
        if im.mode not in ("L", "RGB", "CMYK"):
            return im.convert("RGB")
    elif ext == ".png" and im.mode in ("CMYK", "YCbCr", "LAB", "HSV"):
        return im.convert("RGB")
    return im


# No Windows o os.rename recusa destino existente e e atomico; nos outros sistemas
# ele substitui, por isso la a publicacao usa os.link (ver _publicar).
_PUBLICAR_COM_RENAME = os.name == "nt"


def _publicar(temporario: str, destino: str, sobrescrever: bool) -> None:
    """Move o temporario para o destino. Sem `sobrescrever`, levanta FileExistsError
    se o destino existir, inclusive se apareceu entretanto (mesmo desenho do
    digitarq.py e do hemeroteca_bn.py)."""
    if sobrescrever:
        os.replace(temporario, destino)
        return
    if _PUBLICAR_COM_RENAME:
        os.rename(temporario, destino)
        return
    try:
        os.link(temporario, destino)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError, AttributeError):
        fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0))
        os.close(fd)
        try:
            os.replace(temporario, destino)
        except OSError:
            try:
                if os.path.getsize(destino) == 0:
                    os.remove(destino)  # a reserva vazia e nossa
            except OSError:
                pass
            raise
        return
    try:
        os.remove(temporario)
    except OSError:
        pass


def _abrir_temporario(pasta: str):
    """Temporario exclusivo na pasta do destino, criado com modo 0666 e o umask
    natural do processo, como um ficheiro gravado com open(). O mkstemp criava com
    0600, e a mesma imagem ficava com permissoes diferentes conforme a ferramenta.
    Devolve (descritor, caminho); grava-se pelo descritor, sem reabrir pelo nome."""
    for _ in range(100):
        caminho = os.path.join(pasta, ".it_%s.tmp" % secrets.token_hex(8))
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                         | getattr(os, "O_BINARY", 0), 0o666)
        except FileExistsError:
            continue
        return fd, caminho
    raise FileExistsError("nao foi possivel criar um temporario em %s" % pasta)


def _gravar_atomico(destino: str, escrever, force: bool) -> None:
    """Escreve `escrever(ficheiro)` num temporario da mesma pasta e publica sem
    substituir (salvo `force`)."""
    pasta = os.path.dirname(destino) or "."
    fd, parcial = _abrir_temporario(pasta)
    try:
        with os.fdopen(fd, "wb") as fh:
            escrever(fh)
        try:
            _publicar(parcial, destino, force)
        except FileExistsError:
            raise FileExistsError("'%s' passou a existir durante a gravacao; nada foi "
                                  "sobrescrito." % destino) from None
        parcial = None
    finally:
        if parcial is not None:
            try:
                os.remove(parcial)
            except OSError:
                pass


def save_image(im: "Image.Image", out: str, force: bool = False,
               entrada: Optional[str] = None) -> str:
    """Grava a imagem inferindo o formato pela extensao; cria a pasta se preciso.

    Nunca grava por cima de `entrada`, e so grava por cima de ficheiro existente com
    `force`. Converte o modo de cor para um que o formato aceite (_modo_compativel).
    """
    out = os.path.abspath(out)
    _checar_saida(out, force=force, entrada=entrada)
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    ext = os.path.splitext(out)[1].lower()
    formato = Image.registered_extensions().get(ext)
    if formato is None:
        raise ValueError("extensao de saida desconhecida: %r (use .png, .jpg, .tif...)" % ext)
    save_im = _modo_compativel(im, ext)
    params = {}
    if ext in (".jpg", ".jpeg"):
        params["quality"] = 95
    _gravar_atomico(out, lambda fh: save_im.save(fh, format=formato, **params), force)
    return out


def _abs_box(im: "Image.Image", box_rel: BoxRel) -> Tuple[int, int, int, int]:
    """Converte caixa relativa (0..1) em pixels inteiros, com clamp aos limites."""
    w, h = im.size
    l, t, r, b = box_rel
    left = max(0, min(w, int(round(l * w))))
    top = max(0, min(h, int(round(t * h))))
    right = max(0, min(w, int(round(r * w))))
    bottom = max(0, min(h, int(round(b * h))))
    # Garante pelo menos 1 px em cada eixo, INCLUSIVE quando a caixa cai na
    # borda direita/inferior. A versao anterior fazia `right = min(w, left+1)`:
    # com left == w (caixa tipo 0.999,0,1,1) isso devolvia right == left e o
    # recorte saia com 0 px de largura, contrariando o proprio docstring.
    if right <= left:
        if left < w:
            right = left + 1
        else:
            left, right = max(0, w - 1), w
    if bottom <= top:
        if top < h:
            bottom = top + 1
        else:
            top, bottom = max(0, h - 1), h
    return (left, top, right, bottom)


def _apply_zoom(im: "Image.Image", zoom: float) -> "Image.Image":
    """Amplia por um fator (>1). zoom<=1 ou ~1 nao faz nada. Usa LANCZOS."""
    if zoom is None or zoom <= 1.0001:
        return im
    w, h = im.size
    new_size = (max(1, int(round(w * zoom))), max(1, int(round(h * zoom))))
    return im.resize(new_size, Image.LANCZOS)


# --------------------------------------------------------------------------- #
# Operacoes                                                                    #
# --------------------------------------------------------------------------- #

def _url_para_mensagem(url: str) -> str:
    """A URL sem a parte depois de '?' e de '#': numa URL assinada e ali que vai a
    chave de acesso, e a mensagem de erro acaba em logs."""
    from urllib.parse import urlsplit, urlunsplit
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def download(source: str, out: str, *, is_file_id: bool = False,
             thumb: bool = False, timeout: float = 60.0, force: bool = False) -> str:
    """Baixa uma imagem.

    source: um fileId numerico do DigitArq (quando is_file_id=True) ou um URL.
    thumb : se True e for fileId, usa o endpoint de miniatura em vez do de alta-res.
    force : grava por cima de um ficheiro existente; sem ele, o destino existente e
            recusado ANTES do pedido.
    Devolve o caminho gravado.
    """
    if is_file_id:
        fid = str(source).strip()
        if not fid.isdigit():
            raise ValueError("file-id tem de ser numerico (ex.: 12345)")
        url = (DIGITARQ_THUMB if thumb else DIGITARQ_DISSEMINATION).format(fid=fid)
    else:
        url = str(source).strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("url tem de comecar por http:// ou https://")

    out = os.path.abspath(out)
    _checar_saida(out, force=force)  # antes do pedido, como o digitarq.py
    parent = os.path.dirname(out)
    if parent:
        os.makedirs(parent, exist_ok=True)

    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            cabecalhos = getattr(resp, "headers", None)
    except http.client.HTTPException as exc:
        # A ligacao que cai a meio levanta IncompleteRead, que herda de HTTPException
        # e nao de OSError: o main() nao o apanhava e saia traceback em vez de "ERRO:".
        raise RuntimeError("download incompleto de %s (%s); nada foi gravado"
                           % (_url_para_mensagem(url), exc)) from None
    clen = cabecalhos.get("Content-Length") if cabecalhos is not None else None
    codificado = cabecalhos.get("Content-Encoding") if cabecalhos is not None else None
    if clen is not None and not codificado and str(clen).strip().isdigit() \
            and int(clen) != len(data):
        raise RuntimeError("download incompleto de %s: %d de %s bytes anunciados; nada foi "
                           "gravado" % (_url_para_mensagem(url), len(data), str(clen).strip()))
    if not data:
        raise RuntimeError("download vazio (0 bytes) - verifique o fileId/url")

    # VALIDAR ANTES DE TOCAR NO DESTINO. A versao anterior gravava em `out` e so
    # depois abria com o PIL para conferir: quando vinha HTML de erro, o
    # ficheiro que ja estivesse naquele caminho era destruido de qualquer forma.
    # Aqui a validacao e em memoria, a escrita vai para um temporario e a
    # publicacao nao substitui (salvo --force).
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
    except Exception as exc:
        raise RuntimeError(
            "o conteudo baixado nao e uma imagem valida (talvez HTML de erro); "
            "nada foi gravado em %r" % out
        ) from exc

    _gravar_atomico(out, lambda fh: fh.write(data), force)
    return out


def crop_region(img: "Image.Image | str", box_rel: BoxRel,
                zoom: float = 1.0) -> "Image.Image":
    """Recorta uma regiao (caixa relativa) e aplica zoom opcional."""
    im = load_image(img)
    abs_box = _abs_box(im, box_rel)
    cropped = im.crop(abs_box)
    return _apply_zoom(cropped, zoom)


def folio_corner(img: "Image.Image | str", zoom: float = 6.0,
                 frac: float = 0.18) -> "Image.Image":
    """Recorta o canto superior-direito, onde costuma vir o numero do folio.

    frac: fracao da largura/altura usada para o canto (default 18%).
    """
    frac = max(0.02, min(0.5, float(frac)))
    box_rel: BoxRel = (1.0 - frac, 0.0, 1.0, frac)
    return crop_region(img, box_rel, zoom=zoom)


def enhance(img: "Image.Image | str", threshold: Optional[int] = None,
            zoom: float = 1.0, autocontrast: bool = True,
            invert: bool = False) -> "Image.Image":
    """Realca tinta esmaecida.

    Passos: grayscale -> autocontrast (opcional) -> zoom -> threshold (opcional,
    0..255) -> invert (opcional). threshold=None mantem tons de cinza; com valor,
    binariza (so preto e branco), o que ajuda OCR em tinta fraca. O zoom vem ANTES
    do threshold: ampliar depois, com LANCZOS, trazia de volta tons de cinza e halos,
    e o resultado deixava de ser binario. invert pode ajudar com fundo escuro.
    """
    if threshold is not None:
        thr = int(threshold)
        if not (0 <= thr <= 255):
            raise ValueError("threshold tem de estar entre 0 e 255")
    im = load_image(img).convert("L")
    if autocontrast:
        # cutoff=1 ignora 1% dos extremos (manchas/furos) ao esticar o histograma.
        im = ImageOps.autocontrast(im, cutoff=1)
    im = _apply_zoom(im, zoom)
    if threshold is not None:
        im = im.point(lambda px, t=thr: 255 if px > t else 0, mode="L")
    if invert:
        im = ImageOps.invert(im.convert("L"))
    return im


def split_page(img: "Image.Image | str", side: str,
               zoom: float = 1.0) -> "Image.Image":
    """Divide uma abertura de duas paginas e devolve a metade pedida.

    side: "left" ou "right".
    """
    side = (side or "").strip().lower()
    if side in ("left", "esq", "esquerda", "l"):
        box_rel: BoxRel = (0.0, 0.0, 0.5, 1.0)
    elif side in ("right", "dir", "direita", "r"):
        box_rel = (0.5, 0.0, 1.0, 1.0)
    else:
        raise ValueError("side tem de ser 'left' ou 'right'")
    return crop_region(img, box_rel, zoom=zoom)


# --------------------------------------------------------------------------- #
# CLI                                                                          #
# --------------------------------------------------------------------------- #

def _add_common_out(p: argparse.ArgumentParser, padrao: str) -> None:
    p.add_argument("-o", "--out", default=None, help="caminho de saida (padrao: %s)" % padrao)
    p.add_argument("--force", action="store_true",
                   help="grava por cima de um ficheiro existente (nunca por cima da entrada)")


def _saida_padrao(entrada: str, sufixo: str) -> str:
    """<nome da entrada>_<sufixo>.png na pasta de onde se roda: cada pagina tem o seu
    nome, e dois subagentes em paginas diferentes nao gravam o mesmo ficheiro."""
    base = os.path.splitext(os.path.basename(entrada))[0]
    return "%s_%s.png" % (base, sufixo)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="image_tools.py",
        description="Ferramentas de imagem para leitura paleografica de assentos.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # download
    pd = sub.add_parser("download", help="baixa um fileId do DigitArq ou um URL")
    grp = pd.add_mutually_exclusive_group(required=True)
    grp.add_argument("--file-id", help="fileId numerico do DigitArq (dissemination)")
    grp.add_argument("--url", help="URL direto de uma imagem")
    pd.add_argument("--thumb", action="store_true",
                    help="com --file-id, baixa a miniatura em vez da alta-res")
    pd.add_argument("--timeout", type=float, default=60.0,
                    help="timeout em segundos (default: 60)")
    _add_common_out(pd, "<fileId>.jpg, ou thumb_<fileId>.jpg com --thumb; com --url, obrigatorio")

    # crop
    pc = sub.add_parser("crop", help="recorta uma regiao (caixa relativa) + zoom")
    pc.add_argument("input", help="imagem de entrada")
    pc.add_argument("--box", required=True,
                    help="caixa relativa 'esq,topo,dir,baixo' (0..1)")
    pc.add_argument("--zoom", type=float, default=1.0, help="fator de zoom (>1)")
    _add_common_out(pc, "<entrada>_recorte.png")

    # folio
    pf = sub.add_parser("folio", help="recorta o canto sup-direito (numero do folio)")
    pf.add_argument("input", help="imagem de entrada")
    pf.add_argument("--frac", type=float, default=0.18,
                    help="fracao do canto (default: 0.18)")
    pf.add_argument("--zoom", type=float, default=6.0, help="fator de zoom (>1)")
    _add_common_out(pf, "<entrada>_folio.png")

    # enhance
    pe = sub.add_parser("enhance", help="grayscale + autocontrast (+threshold)")
    pe.add_argument("input", help="imagem de entrada")
    pe.add_argument("--threshold", type=int, default=None,
                    help="binariza em 0..255 (omitido = mantem cinza)")
    pe.add_argument("--no-autocontrast", action="store_true",
                    help="nao aplicar autocontrast")
    pe.add_argument("--invert", action="store_true",
                    help="inverte (util com fundo escuro)")
    pe.add_argument("--zoom", type=float, default=1.0, help="fator de zoom (>1)")
    _add_common_out(pe, "<entrada>_realce.png")

    # split
    ps = sub.add_parser("split", help="divide abertura de 2 paginas (left/right)")
    ps.add_argument("input", help="imagem de entrada")
    ps.add_argument("--side", required=True, choices=["left", "right"],
                    help="metade a manter")
    ps.add_argument("--zoom", type=float, default=1.0, help="fator de zoom (>1)")
    _add_common_out(ps, "<entrada>_pagina-<side>.png")

    return parser


def _safe_stdout() -> None:
    """Saida em UTF-8: em cp1252 (Windows), um nome polaco no ficheiro rebentava o
    print depois de a imagem estar gravada, e o programa respondia ERRO."""
    # No stderr, o que nem UTF-8 escreve sai como \udcXX: o diagnostico nao perde a letra.
    for stream, erros in ((sys.stdout, "replace"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=erros)
        except (AttributeError, ValueError):  # pragma: no cover
            pass


def main(argv: Optional[list] = None) -> int:
    _safe_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "download":
            if args.file_id is not None:
                fid = str(args.file_id).strip()
                out = args.out or ("thumb_%s.jpg" % fid if args.thumb else "%s.jpg" % fid)
                out = download(args.file_id, out, is_file_id=True, thumb=args.thumb,
                               timeout=args.timeout, force=args.force)
            else:
                if not args.out:
                    raise ValueError("com --url, indique o ficheiro de saida com -o (o fim "
                                     "de uma URL qualquer nao e um nome confiavel)")
                out = download(args.url, args.out, is_file_id=False,
                               timeout=args.timeout, force=args.force)
            print(out)
            return 0

        if args.cmd == "crop":
            box = parse_box(args.box)
            im = crop_region(args.input, box, zoom=args.zoom)
            print(save_image(im, args.out or _saida_padrao(args.input, "recorte"),
                             force=args.force, entrada=args.input))
            return 0

        if args.cmd == "folio":
            im = folio_corner(args.input, zoom=args.zoom, frac=args.frac)
            print(save_image(im, args.out or _saida_padrao(args.input, "folio"),
                             force=args.force, entrada=args.input))
            return 0

        if args.cmd == "enhance":
            im = enhance(
                args.input,
                threshold=args.threshold,
                zoom=args.zoom,
                autocontrast=not args.no_autocontrast,
                invert=args.invert,
            )
            print(save_image(im, args.out or _saida_padrao(args.input, "realce"),
                             force=args.force, entrada=args.input))
            return 0

        if args.cmd == "split":
            im = split_page(args.input, args.side, zoom=args.zoom)
            print(save_image(im, args.out or _saida_padrao(args.input, "pagina-" + args.side),
                             force=args.force, entrada=args.input))
            return 0
    except (ValueError, RuntimeError, OSError) as exc:
        _eprint("ERRO: " + str(exc))
        return 2

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
