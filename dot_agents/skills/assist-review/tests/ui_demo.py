"""Rodadas de demonstração do painel, com dados fictícios, para conferir a tela no tmux.

  PR_REVIEW_STATE=$(mktemp -d) uv run -q --with rich --with prompt_toolkit python tests/ui_demo.py rich
  # imprime a pasta da rodada; abra com: review.py ui --dir <pasta>

Cenários: rich (PR grande, regras longas, achados longos com várias evidências e
uma conversa com várias mensagens), small (PR pequeno, um achado), empty (sem
achados). Nada sai da máquina: não há gh nem GitHub envolvidos.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import review_channel as channel  # noqa: E402
import review_diff  # noqa: E402
import review_store as store  # noqa: E402
from test_review import DIFF, FINDING, PR  # noqa: E402

PR_BIG = {"owner": "loja-ficticia", "repo": "carrinho", "number": 482, "head": "9f8e7d6c5b4a",
          "url": "https://github.com/loja-ficticia/carrinho/pull/482",
          "title": "feat(cupom): limita o desconto ao valor dos itens [PAY-4210]", "base": "main",
          "head_ref": "feat/PAY-4210-limite-desconto", "author": "outra", "viewer": "eu", "own": False,
          "draft": True}


def big_diff(files: int = 24) -> str:
    """Diff sintético com muitos arquivos, alguns de caminho longo."""
    parts = []
    names = ["app/Services/Checkout/Coupons/ApplyCouponDiscountToCartTotalAction.php",
             "app/Services/Checkout/Coupons/CouponDiscountCalculator.php",
             "app/Repositories/CouponRepository.php", "app/DTO/Checkout/CartTotalsDTO.php",
             "lang/pt-BR/checkout.php", "tests/Unit/Services/Checkout/Coupons/CouponDiscountCalculatorTest.php"]
    names += [f"app/Services/Checkout/Steps/Step{n:02d}Handler.php" for n in range(files - len(names))]
    for number, name in enumerate(names):
        if number == 0:
            parts.append(f"""diff --git a/{name} b/{name}
new file mode 100644
--- /dev/null
+++ b/{name}
@@ -0,0 +1,14 @@
+<?php
+
+namespace App\\Services\\Checkout\\Coupons;
+
+class ApplyCouponDiscountToCartTotalAction
+{{
+    public function handle(Cart $cart, Coupon $coupon): CartTotalsDTO
+    {{
+        $discount = min($coupon->value, $cart->itemsTotal());
+        $total = $cart->itemsTotal() - $discount + $cart->shippingTotal();
+
+        return new CartTotalsDTO(items: $cart->itemsTotal(), discount: $discount, total: $total);
+    }}
+}}
""")
            continue
        parts.append(f"""diff --git a/{name} b/{name}
--- a/{name}
+++ b/{name}
@@ -10,4 +10,5 @@ class X
     public function run(): void
     {{
-        $this->old();
+        $this->new();
+        $this->log('etapa {number} concluída com o desconto já limitado ao valor dos itens do carrinho');
     }}
""")
    return "".join(parts)


LONG = ("O desconto agora é limitado ao valor dos itens, mas o frete continua somado depois. Com um cupom de "
        "R$ 50 num carrinho de R$ 30 em itens e R$ 25 de frete, o desconto vira 30 e o total fica "
        "30 - 30 + 25 = R$ 25. Antes, o total ficava 30 - 50 + 25 = R$ 5, o que era o problema relatado. A "
        "tarefa, porém, diz que o cupom de frete grátis também conta como desconto, e esse caminho não passa "
        "por esta action: ele aplica o desconto em CartTotalsDTO::withShippingDiscount, que não tem o mesmo "
        "limite.")

BRIEFING = {
    "type": "briefing", "title": "Limita o desconto do cupom ao valor dos itens",
    "goal": "Impedir que um cupom deixe o total do pedido negativo ou menor que o frete, sem mudar como o "
            "cliente escolhe e aplica o cupom.",
    "solution": "Uma action nova calcula o desconto como o menor valor entre o cupom e o total dos itens. O "
                "frete entra depois do desconto.",
    "rules": [
        {"text": "O desconto nunca passa do valor dos itens", "basis": "confirmed", "source": "PAY-4210, critério 1"},
        {"text": "O frete não recebe desconto de cupom de valor fixo", "basis": "confirmed",
         "source": "PAY-4210, critério 2"},
        {"text": "Cupom de frete grátis segue a mesma regra, contando o frete como item, quando o carrinho tem "
                 "assinatura ativa e o cupom foi emitido antes da mudança de política de outubro", "basis": "inferred",
         "source": "leitura do CouponDiscountCalculator; a tarefa não fala de assinatura"},
        {"text": "O que fazer com o saldo do cupom que sobra", "basis": "unknown",
         "source": "ninguém escreveu; a tarefa só diz que não vira crédito"},
    ],
    "checks": [{"name": "PHPStan", "status": "ok"}, {"name": "PHPUnit", "status": "ok", "detail": "412 testes"},
               {"name": "Sonar", "status": "warn", "detail": "2 apontamentos abertos, um já conferido e inválido"}],
    "task": "PAY-4210, em andamento. Sem reviews humanos ainda.",
    "limits": ["Não rodei os testes localmente", "Não vi o fluxo do app móvel, que usa outra rota",
               "Não sei se há cupons de frete grátis antigos ainda válidos"],
}

FINDINGS = [
    {"type": "finding", "fid": "f1", "rev": 1, "title": "Cupom de frete grátis fica fora do limite",
     "category": "regra de negócio", "severity": "high", "confidence": "medium", "blocking": True,
     "requires_check": True, "kind": "issue", "origin": "introduced",
     "path": "app/Services/Checkout/Coupons/ApplyCouponDiscountToCartTotalAction.php", "line": 10, "side": "RIGHT",
     "start_line": 9, "explanation": LONG,
     "scenario": "Carrinho com R$ 30 em itens e R$ 25 de frete, cupom FRETE50 de R$ 50. O desconto do frete vai "
                 "para withShippingDiscount, sem limite: 30 + 25 - 50 = R$ 5, abaixo do frete.",
     "impact": "O total fica menor que o frete, e a loja paga a diferença à transportadora: R$ 20 por pedido "
               "nesse exemplo.",
     "evidence": [{"label": "limite só nesta action", "ref": "ApplyCouponDiscountToCartTotalAction.php:9"},
                  {"label": "frete grátis aplicado em outro método, sem min()", "ref": "CartTotalsDTO.php:41"},
                  {"label": "critério 2 da tarefa", "ref": "PAY-4210"},
                  {"label": "teste cobre só cupom de valor fixo", "ref": "CouponDiscountCalculatorTest.php:18"}],
     "assumptions": ["Só é problema se cupons de frete grátis ainda puderem ser usados junto com cupom de valor"],
     "comment": "o cupom de frete grátis passa por CartTotalsDTO::withShippingDiscount, que não tem esse limite. "
                "com R$ 30 em itens, R$ 25 de frete e um FRETE50, o total fica 30 + 25 - 50 = R$ 5. não vale "
                "aplicar o mesmo min() lá?", "humanized": True},
    {"type": "finding", "fid": "f2", "rev": 1, "title": "Mensagem de log com valor fixo",
     "category": "observabilidade", "severity": "low", "confidence": "high", "blocking": False, "kind": "suggestion",
     "origin": "introduced", "path": "app/Services/Checkout/Steps/Step00Handler.php", "line": 12, "side": "RIGHT",
     "explanation": "O log diz que o desconto foi limitado mesmo quando o cupom é menor que os itens.",
     "impact": "Quem investigar um pedido vai achar que o limite agiu sem ter agido.",
     "evidence": [{"label": "texto fixo", "ref": "Step00Handler.php:12"}],
     "comment": "esse log aparece mesmo quando o limite não age. que tal logar o desconto calculado?",
     "humanized": True},
    {"type": "finding", "fid": "f3", "rev": 1, "title": "Nome do método", "category": "legibilidade",
     "severity": "nit", "confidence": "high", "blocking": False, "path": "app/Repositories/CouponRepository.php",
     "line": 12, "side": "RIGHT", "explanation": "new() diz pouco.", "comment": "nit: talvez applyLimitedDiscount?"},
]

CHAT = [
    ("O frete grátis antigo ainda existe em produção?",
     "Não consigo ver produção. No código, CouponType::FreeShipping ainda é aceito no checkout "
     "(CouponValidator.php:33) e não há data de expiração para ele."),
    ("E se o cupom for de 100% dos itens?",
     "Com 100% dos itens, o desconto é igual ao valor dos itens: 30 - 30 = 0, e o total fica só com o frete, "
     "R$ 25. Isso bate com o critério 1."),
    ("Isso vale para o app?", "O app usa /api/v2/cart/totals, que chama a mesma action (CartController.php:88). "
                              "Vale igual."),
]


def build(scenario: str) -> Path:
    if scenario == "rich":
        run = store.create_run(dict(PR_BIG), "padrão", f"demo-{channel.new_id()[:6]}")
        store.write_json(run / "diff.json", review_diff.parse(big_diff()))
        for message in [BRIEFING, *FINDINGS]:
            channel.send(run / channel.TO_UI, message)
        for question, answer in CHAT:
            sent = channel.send(run / channel.TO_AGENT, {"type": "chat", "context": {"kind": "finding", "fid": "f1"},
                                                         "text": question})
            channel.send(run / channel.TO_UI, {"type": "reply", "text": answer, "reply_to": sent["id"]})
        return run
    run = store.create_run(dict(PR), "padrão", f"demo-{channel.new_id()[:6]}")
    store.write_json(run / "diff.json", review_diff.parse(DIFF))
    if scenario == "small":
        messages = [{"type": "briefing", "title": "Novos cupons", "goal": "Aceitar mais cupons.",
                     "solution": "Tabela de descontos.",
                     "rules": [{"text": "Total nunca negativo", "basis": "inferred"}],
                     "checks": [{"name": "pytest", "status": "ok"}]}, FINDING]
    else:
        messages = [{"type": "briefing", "title": "Sem achados", "goal": "Trocar o if por um dicionário.",
                     "checks": [{"name": "pytest", "status": "ok"}], "limits": []}]
    for message in messages:
        channel.send(run / channel.TO_UI, message)
    return run


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else "rich"))
