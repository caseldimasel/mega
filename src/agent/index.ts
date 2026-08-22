import Anthropic from "@anthropic-ai/sdk";
import { config } from "../config.js";
import { logger } from "../logger.js";
import {
  appendMessage,
  getConversation,
  getRecentMessages,
  type MessageRow,
} from "../db.js";
import { SYSTEM_PROMPT, conversationContext } from "./prompt.js";
import { TOOLS, executeTool } from "./tools.js";

const client = new Anthropic(
  config.ANTHROPIC_API_KEY ? { apiKey: config.ANTHROPIC_API_KEY } : {},
);

/**
 * El bucle de herramientas se escribe a mano (en vez de usar el tool runner)
 * porque necesitamos persistir cada turno intermedio en la base de datos según
 * ocurre: si el proceso se cae a mitad de una llamada a herramienta, la
 * conversación tiene que poder reconstruirse tal cual estaba.
 */
export async function runAgent(waId: string): Promise<string[]> {
  const conversation = getConversation(waId);
  const profileName = conversation?.profile_name ?? null;

  const history = normalizeHistory(getRecentMessages(waId, 40));
  if (history.length === 0) {
    logger.warn({ waId }, "Se pidió una respuesta sin historial");
    return [];
  }

  withContextBlock(history, {
    profileName,
    // El primer mensaje del cliente ya está guardado, así que un historial de
    // un solo turno significa que es la primera vez que escribe.
    isFirstContact: history.length === 1,
  });

  const replies: string[] = [];

  for (let iteration = 0; iteration < config.MAX_AGENT_ITERATIONS; iteration++) {
    const response = await client.messages.create({
      model: config.CLAUDE_MODEL,
      max_tokens: 8000,
      thinking: { type: "adaptive" },
      output_config: { effort: config.CLAUDE_EFFORT },
      // El prefijo (herramientas + sistema) es idéntico en todas las
      // conversaciones, así que se cachea una vez y lo reutilizan todas.
      system: [
        {
          type: "text",
          text: SYSTEM_PROMPT,
          cache_control: { type: "ephemeral" },
        },
      ],
      tools: TOOLS,
      messages: history,
    });

    if (response.stop_reason === "refusal") {
      logger.warn(
        { waId, details: response.stop_details },
        "El modelo rechazó la petición",
      );
      return replies;
    }

    history.push({ role: "assistant", content: response.content });
    appendMessage({
      waId,
      role: "assistant",
      content: response.content,
      preview: textOf(response.content),
    });

    const text = textOf(response.content);
    if (text) replies.push(text);

    const toolUses = response.content.filter(
      (block): block is Anthropic.ToolUseBlock => block.type === "tool_use",
    );
    if (toolUses.length === 0) break;

    const results: Anthropic.ToolResultBlockParam[] = [];
    let handoff = false;

    for (const toolUse of toolUses) {
      try {
        const outcome = await executeTool(toolUse.name, toolUse.input, {
          waId,
          profileName,
        });
        if (outcome.handoff) handoff = true;
        results.push({
          type: "tool_result",
          tool_use_id: toolUse.id,
          content: outcome.result,
        });
      } catch (error) {
        logger.error(
          { error, tool: toolUse.name, waId },
          "Fallo al ejecutar una herramienta",
        );
        results.push({
          type: "tool_result",
          tool_use_id: toolUse.id,
          is_error: true,
          content:
            "La herramienta ha fallado. No se lo cuentes al cliente con detalle técnico: dile que lo confirmas en un momento y pasa la conversación a un humano si el dato era imprescindible.",
        });
      }
    }

    history.push({ role: "user", content: results });
    appendMessage({ waId, role: "user", content: results });

    // Tras escalar dejamos que el modelo escriba la despedida, pero no que
    // siga trabajando el caso.
    if (handoff && iteration >= config.MAX_AGENT_ITERATIONS - 1) break;
  }

  return replies;
}

/**
 * La API exige que el historial empiece por un turno de usuario que no sea un
 * `tool_result` huérfano. Al recortar por antigüedad podemos partir un ciclo de
 * herramientas por la mitad, así que descartamos desde el principio hasta
 * encontrar un turno de usuario válido.
 */
function normalizeHistory(rows: MessageRow[]): Anthropic.MessageParam[] {
  const messages: Anthropic.MessageParam[] = rows.map((row) => ({
    role: row.role,
    content: JSON.parse(row.content) as Anthropic.ContentBlockParam[],
  }));

  let start = 0;
  while (start < messages.length) {
    const message = messages[start]!;
    const content = message.content as Anthropic.ContentBlockParam[];
    const isOrphanToolResult =
      Array.isArray(content) && content.some((b) => b.type === "tool_result");
    if (message.role === "user" && !isOrphanToolResult) break;
    start++;
  }

  return messages.slice(start);
}

/** Pega el contexto de la conversación al final del último turno del usuario. */
function withContextBlock(
  messages: Anthropic.MessageParam[],
  params: { profileName: string | null; isFirstContact: boolean },
): void {
  const last = messages[messages.length - 1];
  if (!last || last.role !== "user" || !Array.isArray(last.content)) return;

  last.content = [
    ...last.content,
    { type: "text", text: conversationContext(params) },
  ];
}

function textOf(content: Anthropic.ContentBlock[]): string {
  return content
    .filter((block): block is Anthropic.TextBlock => block.type === "text")
    .map((block) => block.text)
    .join("\n")
    .trim();
}
