import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"

export function FrameworkSetupChoices({
  existing,
  onToggle,
  existingHelp,
  existingLabel,
  firstHelp,
}: {
  existing: boolean
  onToggle: () => void
  existingHelp: string
  existingLabel: string
  firstHelp: string
}) {
  const { t } = useTranslation()
  return (
    <div className="grid gap-3 md:grid-cols-2">
      <div className="rounded-xl border border-border bg-background p-4">
        <h3 className="text-sm font-semibold text-foreground">
          {t("langfuseOnboarding.existingSdkTitle")}
        </h3>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          {existingHelp}
        </p>
        <Button
          type="button"
          variant={existing ? "secondary" : "outline"}
          size="sm"
          className="mt-4 h-auto max-w-full whitespace-normal"
          aria-pressed={existing}
          onClick={onToggle}
        >
          {existingLabel}
        </Button>
      </div>
      <div className="rounded-xl border border-border bg-background p-4">
        <h3 className="text-sm font-semibold text-foreground">
          {t("langfuseOnboarding.firstSetupTitle")}
        </h3>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          {firstHelp}
        </p>
      </div>
    </div>
  )
}
