import pymupdf
import pytest


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory):
    """PDF minusculo gerado por codigo (sem material protegido)."""
    path = tmp_path_factory.mktemp("pdf") / "sample.pdf"
    doc = pymupdf.open()

    def page(n, body_lines, heading=None, sidebar=None):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((72, 30), "Livro de Teste - Cabecalho", fontsize=8)
        pg.insert_text((290, 820), str(n), fontsize=9)
        y = 90
        if heading:
            pg.insert_text((72, y), heading, fontsize=20, fontname="hebo")
            y += 40
        for ln in body_lines:
            pg.insert_textbox(pymupdf.Rect(72, y, 523, y + 60), ln, fontsize=10)
            y += 70
        if sidebar:
            r = pymupdf.Rect(72, y + 10, 523, y + 130)
            pg.draw_rect(r, color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
            pg.insert_textbox(pymupdf.Rect(80, y + 16, 515, y + 40), sidebar[0], fontsize=10, fontname="hebo")
            pg.insert_textbox(pymupdf.Rect(80, y + 44, 515, y + 125), sidebar[1], fontsize=10)

    page(1, ["Texto de abertura do livro de teste com algumas palavras."], "Capitulo Um")
    page(2, ["Ambidestria permite usar as duas maos sem penalidade. Custo: 5 pontos.",
             "Outra regra: Visao Noturna reduz penalidades no escuro."],
         sidebar=("Exemplo", "Joao usa Ambidestria para lutar com duas espadas."))
    page(3, ["Mais regras de combate sao descritas aqui em detalhe."], "Combate")
    page(4, ["Manobras de combate incluem ataque e defesa total."])
    page(5, ["Texto final do capitulo."])
    page(6, [f"Ambidestria, {i}" for i in range(9)], "Indice")
    doc.save(path)
    return str(path)
