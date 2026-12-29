"""HWP 레코드에서 읽은 표의 셀과 중첩 구조를 보존한다."""


class RichTable:
    """표 하나 (서식 보존판). 칸마다 위치·합침·글자에 더해 배경색과 테두리를 보관하고,
    표 안의 표는 칸에 섞지 않고 children으로 따로 둔다."""

    def __init__(self, level):
        self.level = level
        self.rows = self.cols = 0
        self.cells = []
        self.caption = []
        self.in_caption = False
        self.children = []

    def add_text(self, text):
        if self.in_caption:
            self.caption.append(text)
        elif self.cells:
            self.cells[-1]["parts"].append(text)
