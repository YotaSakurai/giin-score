import type { Metadata } from "next";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";

export const metadata: Metadata = {
  title: "スコア算出方法",
  description:
    "GiinScoreのスコアリング手法・5軸スコア・正規化方法・データソース・限界について説明します。",
};

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-8">
      <h1 className="text-2xl font-bold text-foreground mb-2">スコア算出方法</h1>
      <p className="text-sm text-muted-foreground mb-8">GiinScoreのスコアリング手法と、その限界について説明します</p>

      {/* 免責表示 */}
      <div className="mb-8 rounded-lg bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-800 px-4 py-3">
        <p className="text-sm text-amber-800 dark:text-amber-200 font-medium mb-1">重要な注意事項</p>
        <p className="text-xs text-amber-700 dark:text-amber-300">
          本スコアは中立な指標ではありません。国力・国民生活の向上と質疑時間の生産性を核に、与党側を概ね支持し、若年層→高齢層への移転是正・社会保障支出削減・消費税減税を支持する観点を明示したうえで、行動ベースの基準を一律適用しています。個人名・政党名による順位操作はしていません。
        </p>
      </div>

      {/* 評価の原則 */}
      <h2 className="text-xl font-bold text-foreground mb-4">評価の原則</h2>
      <div className="space-y-4 mb-8">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">能力至上主義</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">
            政治家の評価は立法・政策立案における実質的な能力と成果で決まります。
            スキャンダル・金銭問題・品性の問題は、能力の評価とは独立しています。
            能力の高い政治家は、個人的問題があってもスコアが高くなります。
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">質疑時間の生産性</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>国会の質疑時間は有限の国家資源です。以下は非生産的な時間の消費とみなします:</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>スキャンダル追及のみの質問（制度改善提案を伴わないもの）</li>
              <li>公開情報の確認だけの質問</li>
              <li>メディア向けのパフォーマンス質問</li>
              <li>答弁済み内容の繰り返し質問</li>
            </ul>
            <p>一方、法案・予算・制度の具体的な改善提案や独自調査に基づく追及は生産的な質問として高評価となります。</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">観点の明示（中立ではない）</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">
            与党側を概ね支持する立場から、成立閣法の成果と閣法への賛成を上限付きで評価します。厳しく追及する側が正しいとは扱わず、質問の前提と責任範囲の正しさを見ます。野党のパフォーマンス政治は質問・答弁品質で減点します。財政観は若年層→高齢層への移転是正・社会保障支出削減・消費税減税の支持、所得制限付き支援金への懐疑です。
          </CardContent>
        </Card>
      </div>

      <Separator className="my-8" />

      {/* 5軸スコア説明 */}
      <h2 className="text-xl font-bold text-foreground mb-4">5軸スコア</h2>
      <p className="text-sm text-muted-foreground mb-6">
        GiinScoreは、上記の観点を明示したうえで、以下の5つの軸で議員の行動と成果を定量化します。
      </p>

      <div className="space-y-4 mb-8">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">1. 立法活動スコア (LAS) - デフォルト重み: 30%</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>法案の発議と委員会での質疑活動を計測します。</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>法案発議（筆頭・共同の重み合計を飽和型で換算、上限30点）</li>
              <li>実効発言量（1発言1200字で頭打ち）× 質問・答弁品質の二乗で重み付け（上限55点、閣僚・委員長は答弁が職務のため上限25点）。短い発言の積み上げでは稼げません</li>
              <li>質問主意書（上限8点）</li>
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">2. 投票行動スコア (VBS) - デフォルト重み: 15%</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>投票への参加率を計測します。</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>参加率90%・閣法賛成率80%で50点になる中心化スケールで評価します</li>
              <li>閣法への反対が多いほど下がります（観点の明示）</li>
              <li>投票記録が構造的に無い衆議院は欠測として総合から除外します（0点にも高得点にもしません）</li>
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">3. 政策影響力スコア (PIS) - デフォルト重み: 25%</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>発議した法案の成立度合いを計測します。</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>本人発議の成立法案（上限70点）</li>
              <li>答弁付き質問主意書（上限20点、量産では稼げません）</li>
              <li>成立閣法の政府成果配分: 閣僚は上限70点、与党一般議員は上限35点、個人の活動量で按分</li>
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">4. 透明性スコア (TS) - デフォルト重み: 10%</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>公開活動への参加度を計測します。</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>発言した会議の種類の多様性（飽和型、上限60点）</li>
              <li>政治資金の透明性（データがある場合、上限40点）</li>
            </ul>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">5. 質問・答弁品質スコア (QQS) - デフォルト重み: 20%</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground space-y-2">
            <p>国会での質疑内容をAIが分析し、質の高い政策議論ができているかを評価します。建設性（前提・責任範囲の正確さと対案）と国益（財政観との整合を含む）を重く再重み付けします。</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>政策的関連性: 国民生活・経済・安全保障に直接影響する政策課題か</li>
              <li>建設性: 対案や改善提案を伴う質問か（スキャンダル追及のみは低評価）</li>
              <li>専門性: 独自の調査・データに基づく追及か</li>
              <li>国益貢献度: 国力向上・国民生活改善への直接的な貢献度</li>
            </ul>
            <p className="mt-2 text-xs">※ 分析5件未満は欠測として総合から除外します</p>
          </CardContent>
        </Card>
      </div>

      <Separator className="my-8" />

      {/* 絶対尺度とグレード */}
      <h2 className="text-xl font-bold text-foreground mb-4">採点方式（v2・絶対尺度）</h2>
      <Card className="mb-8">
        <CardContent className="p-6 text-sm text-muted-foreground space-y-2">
          <p>比較群内パーセンタイルは廃止し、<strong>絶対尺度（飽和型スケーリング）</strong>で採点します。実績がほぼ無い軸はほぼ0点になり、周りが0だからといって高得点にはなりません。</p>
          <ul className="list-disc pl-5 space-y-1">
            <li>対象は会期内に活動実績があり政党情報のある議員のみ（政府参考人・参考人は除外、同一人物の衆参重複は代表1件）</li>
            <li>欠測軸（衆議院の投票、質問・答弁品質の分析不足など）は0点にせず、総合の重みから除外して再正規化します</li>
            <li>観点反映の上限: 成立閣法の配分は政策影響力軸内で閣僚70点・与党一般35点まで、閣法賛成は投票軸の中心化スケール内</li>
          </ul>
          <p className="mt-4"><strong>総合スコア</strong> = LAS×0.30 + VBS×0.15 + PIS×0.25 + TS×0.10 + QQS×0.20（欠測軸は除外）</p>
        </CardContent>
      </Card>

      <h2 className="text-xl font-bold text-foreground mb-4">グレード</h2>
      <div className="grid grid-cols-5 gap-2 mb-8">
        {[
          { grade: "A", range: "35以上", color: "bg-emerald-500" },
          { grade: "B", range: "28-34", color: "bg-blue-500" },
          { grade: "C", range: "20-27", color: "bg-yellow-500" },
          { grade: "D", range: "12-19", color: "bg-orange-500" },
          { grade: "F", range: "12未満", color: "bg-red-500" },
        ].map(({ grade, range, color }) => (
          <Card key={grade} className="text-center">
            <CardContent className="p-4">
              <div className={`mx-auto h-10 w-10 rounded-full ${color} flex items-center justify-center text-white font-bold mb-2`}>
                {grade}
              </div>
              <p className="text-xs text-muted-foreground">{range}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      <Separator className="my-8" />

      {/* デフォルト重みの根拠 */}
      <h2 className="text-xl font-bold text-foreground mb-4">デフォルト重みの根拠</h2>
      <Card className="mb-8">
        <CardContent className="p-6 text-sm text-muted-foreground space-y-2">
          <p>デフォルトの重み配分（LAS 30%, VBS 15%, PIS 25%, TS 10%, QQS 20%）は以下の考え方に基づいています:</p>
          <ul className="list-disc pl-5 space-y-1">
            <li><strong>立法活動 (30%)</strong>: 議員の本来的職務である立法に最大の重みを付与</li>
            <li><strong>投票行動 (15%)</strong>: 参加と閣法賛成。衆議院は記録が無いため欠測</li>
            <li><strong>政策影響力 (25%)</strong>: 実際の政策実現への貢献度</li>
            <li><strong>透明性 (10%)</strong>: データソースが限定的なため、やや低めに設定</li>
            <li><strong>質問・答弁品質 (20%)</strong>: 国会質疑の質はサービス理念「質疑時間の生産性」に直結する重要指標</li>
          </ul>
          <p className="mt-2">ユーザーはスライダーでこの重みを自由に変更でき、自分の価値観に基づいた評価が可能です。</p>
        </CardContent>
      </Card>

      <Separator className="my-8" />

      {/* データソース */}
      <h2 className="text-xl font-bold text-foreground mb-4">データソース</h2>
      <Card className="mb-8">
        <CardContent className="p-6">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-muted-foreground">
                  <th scope="col" className="pb-2">データ</th>
                  <th scope="col" className="pb-2">ソース</th>
                  <th scope="col" className="pb-2">取得方法</th>
                </tr>
              </thead>
              <tbody className="text-muted-foreground">
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">発言記録</td>
                  <td>国会会議録API (kokkai.ndl.go.jp)</td>
                  <td>REST API</td>
                </tr>
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">法案情報</td>
                  <td>SmartNews SMRI GitHub (CSV)</td>
                  <td>ダウンロード</td>
                </tr>
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">議案詳細・提出者</td>
                  <td>衆議院Webサイト (shugiin.go.jp)</td>
                  <td>スクレイピング</td>
                </tr>
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">投票記録</td>
                  <td>参議院Webサイト (sangiin.go.jp)</td>
                  <td>スクレイピング</td>
                </tr>
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">質問主意書</td>
                  <td>参議院Webサイト (sangiin.go.jp)</td>
                  <td>スクレイピング</td>
                </tr>
                <tr className="border-b hover:bg-muted/50 transition-colors">
                  <td className="py-2">議員プロフィール</td>
                  <td>衆議院・参議院Webサイト</td>
                  <td>スクレイピング</td>
                </tr>
                <tr className="hover:bg-muted/50 transition-colors">
                  <td className="py-2">質問・答弁品質分析</td>
                  <td>Claude Haiku (AI分析)</td>
                  <td>LLM API</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="text-xs text-muted-foreground mt-4">
            データは週次で自動更新されます。最終更新日はフッターに表示しています。
          </p>
        </CardContent>
      </Card>

      <Separator className="my-8" />

      {/* 限界 */}
      <h2 className="text-xl font-bold text-foreground mb-4">スコアの限界</h2>
      <Card className="mb-8">
        <CardContent className="p-6 text-sm text-muted-foreground space-y-2">
          <ul className="list-disc pl-5 space-y-2">
            <li>観点を明示した指標であり、中立な評価ではありません。観点に同意しない場合の順位の受け取り方は変わります</li>
            <li>議員の活動は国会内に限らず、地元活動・政党内活動・外交活動等は含まれません</li>
            <li>閣僚は答弁発言の上限を下げ、成立閣法の成果配分で評価します。法案発議者データが欠けている会期では議員立法の個人配分ができません</li>
            <li>データソースの更新頻度や欠損により、一部のデータが反映されない場合があります</li>
            <li>議員名の名寄せ（同一人物の特定）に誤りが含まれる可能性があります</li>
            <li>スクレイピング対象サイトのHTML構造変更により、一時的にデータ取得が停止する可能性があります</li>
          </ul>
        </CardContent>
      </Card>

      <Separator className="my-8" />

      {/* FAQ */}
      <h2 className="text-xl font-bold text-foreground mb-4">よくある質問</h2>
      <div className="space-y-4">
        {[
          {
            q: "総合スコアと各軸の値が合わないように見えるのはなぜ？",
            a: "欠測軸（衆議院の投票など）は重みから除外して再正規化するため、単純な加重平均とは一致しません。デフォルトの重みは立法30%・投票15%・影響25%・透明10%・質問20%です。",
          },
          {
            q: "スキャンダルや人格の問題はスコアに影響しないの？",
            a: "影響しません。GiinScoreは「能力至上主義」の原則に基づき、立法・政策立案における実質的な成果のみを評価します。個人的なスキャンダルがあっても、国会での活動量と質が高ければ高スコアになります。",
          },
          {
            q: "異なる会期のスコアは比較できる？",
            a: "絶対尺度のため会期間の比較は可能です。ただし会期の長さや成立法案数など、機会の量が会期ごとに違う点にご注意ください。",
          },
          {
            q: "自分の価値観で重みを変えられる？",
            a: "議員詳細ページの「スコアの重みカスタマイズ」セクションで、5軸それぞれの重みをスライダーで自由に変更できます。例えば質問・答弁品質を重視したい場合は、その軸の重みを上げてください。",
          },
          {
            q: "閣僚や党幹部のスコアが低いのはなぜ？",
            a: "閣僚は答弁品質ルーブリック（正面応答・具体性・前提/責任範囲の訂正）で同じ軸を評価します。答弁発言の立法活動上限は下げたまま、成立閣法の成果配分も受けます。委員長は手続き役のため欠測のままです。",
          },
        ].map((item) => (
          <Card key={item.q}>
            <CardContent className="p-4">
              <p className="text-sm font-medium text-foreground mb-2">{item.q}</p>
              <p className="text-sm text-muted-foreground">{item.a}</p>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
